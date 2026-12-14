//! The photo grid: a virtualised `GridView` over a `ListStore` of entries,
//! with tiles that toggle selection on click.

use std::cell::{Cell, RefCell};
use std::rc::{Rc, Weak};

use gtk::prelude::*;
use gtk::{gdk, gio, glib, pango};
use image::RgbImage;

use crate::models::PhotoFile;
use crate::ui::logic::tile_caption;
use crate::ui::signal::Signal;

const TILE_SIZE: i32 = 200;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ThumbState {
    Pending,
    Loading,
    Ready,
    Error,
    Skipped,
}

/// One scanned file plus its UI state. Shared between the store and the window.
pub struct PhotoEntry {
    pub file: RefCell<PhotoFile>,
    pub thumbnail: RefCell<Option<gdk::Texture>>,
    pub thumb_state: Cell<ThumbState>,
    /// The tile currently showing this entry, if it is on screen.
    tile: RefCell<Weak<PhotoTile>>,
}

impl PhotoEntry {
    pub fn new(file: PhotoFile) -> Rc<Self> {
        let state = if file.is_video {
            ThumbState::Skipped
        } else {
            ThumbState::Pending
        };
        Rc::new(Self {
            file: RefCell::new(file),
            thumbnail: RefCell::default(),
            thumb_state: Cell::new(state),
            tile: RefCell::default(),
        })
    }

    /// Repaint the on-screen tile, if any; off-screen tiles catch up on bind.
    pub fn refresh(&self) {
        let tile = self.tile.borrow().upgrade();
        if let Some(tile) = tile {
            tile.show(self);
        }
    }
}

pub fn texture_from(image: RgbImage) -> gdk::Texture {
    let (w, h) = image.dimensions();
    gdk::MemoryTexture::new(
        w as i32,
        h as i32,
        gdk::MemoryFormat::R8g8b8,
        &glib::Bytes::from_owned(image.into_raw()),
        (w * 3) as usize,
    )
    .upcast()
}

struct PhotoTile {
    root: gtk::Overlay,
    stack: gtk::Stack,
    picture: gtk::Picture,
    placeholder: gtk::Image,
    checkbox: gtk::CheckButton,
    filename: gtk::Label,
    date: gtk::Label,
}

impl PhotoTile {
    fn new() -> Rc<Self> {
        let root = gtk::Overlay::new();
        root.add_css_class("photo-tile");
        root.set_size_request(TILE_SIZE, TILE_SIZE);

        let stack = gtk::Stack::new();
        stack.set_size_request(TILE_SIZE, TILE_SIZE);
        let picture = gtk::Picture::builder()
            .can_shrink(true)
            .content_fit(gtk::ContentFit::Cover)
            .build();
        stack.add_named(&picture, Some("picture"));
        let placeholder = gtk::Image::builder().pixel_size(64).build();
        placeholder.add_css_class("dim-label");
        stack.add_named(&placeholder, Some("placeholder"));
        root.set_child(Some(&stack));

        // Purely visual: the tile-wide click gesture does the toggling.
        let checkbox = gtk::CheckButton::builder()
            .halign(gtk::Align::Start)
            .valign(gtk::Align::Start)
            .margin_top(6)
            .margin_start(6)
            .can_target(false)
            .build();
        root.add_overlay(&checkbox);

        let caption = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .spacing(2)
            .valign(gtk::Align::End)
            .margin_start(6)
            .margin_end(6)
            .margin_bottom(6)
            .can_target(false)
            .build();
        caption.add_css_class("tile-caption");
        let filename = gtk::Label::builder()
            .xalign(0.0)
            .ellipsize(pango::EllipsizeMode::End)
            .build();
        filename.add_css_class("caption-heading");
        let date = gtk::Label::builder().xalign(0.0).build();
        date.add_css_class("caption");
        caption.append(&filename);
        caption.append(&date);
        root.add_overlay(&caption);

        let click = gtk::GestureClick::new();
        let cb = checkbox.clone();
        click.connect_released(move |_, _, _, _| cb.set_active(!cb.is_active()));
        root.add_controller(click);

        let overlay = root.clone();
        checkbox.connect_toggled(move |b| {
            if b.is_active() {
                overlay.add_css_class("selected")
            } else {
                overlay.remove_css_class("selected")
            }
        });

        Rc::new(Self {
            root,
            stack,
            picture,
            placeholder,
            checkbox,
            filename,
            date,
        })
    }

    fn show(&self, entry: &PhotoEntry) {
        let file = entry.file.borrow();
        self.filename
            .set_text(&file.path.file_name().unwrap_or_default().to_string_lossy());
        self.date.set_text(&tile_caption(&file));
        if file.is_video {
            self.placeholder
                .set_icon_name(Some("video-x-generic-symbolic"));
            self.stack.set_visible_child_name("placeholder");
        } else if let Some(texture) = entry.thumbnail.borrow().as_ref() {
            self.picture.set_paintable(Some(texture));
            self.stack.set_visible_child_name("picture");
        } else {
            self.placeholder.set_icon_name(Some("image-missing"));
            self.stack.set_visible_child_name("placeholder");
        }
    }
}

pub struct PhotoGrid {
    pub widget: gtk::ScrolledWindow,
    store: gio::ListStore,
    selection: gtk::MultiSelection,
    pub selection_changed: Signal<()>,
}

fn entry_of(item: &glib::Object) -> Rc<PhotoEntry> {
    item.downcast_ref::<glib::BoxedAnyObject>()
        .expect("grid item")
        .borrow::<Rc<PhotoEntry>>()
        .clone()
}

impl PhotoGrid {
    pub fn new() -> Rc<Self> {
        let store = gio::ListStore::new::<glib::BoxedAnyObject>();
        let selection = gtk::MultiSelection::new(Some(store.clone()));
        let factory = gtk::SignalListItemFactory::new();
        // Suppresses tile→selection writes while selection→tile syncs run.
        let syncing = Rc::new(Cell::new(false));

        let sel = selection.clone();
        factory.connect_setup(move |_, obj| {
            let list_item = obj.downcast_ref::<gtk::ListItem>().expect("ListItem");
            let tile = PhotoTile::new();
            list_item.set_child(Some(&tile.root));
            // The tile's own click drives selection, not GridView's.
            list_item.set_selectable(false);
            list_item.set_activatable(false);

            let sync = {
                let (tile, sel, syncing) = (Rc::downgrade(&tile), sel.downgrade(), syncing.clone());
                move |position: u32| {
                    let (Some(tile), Some(sel)) = (tile.upgrade(), sel.upgrade()) else {
                        return;
                    };
                    let selected = sel.is_selected(position);
                    if tile.checkbox.is_active() != selected {
                        syncing.set(true);
                        tile.checkbox.set_active(selected);
                        syncing.set(false);
                    }
                }
            };

            // Bind/unbind as GridView recycles this item for other rows.
            let bound: Rc<RefCell<Option<Rc<PhotoEntry>>>> = Rc::default();
            {
                let (tile, bound, sync) = (tile.clone(), bound.clone(), sync.clone());
                list_item.connect_notify_local(Some("item"), move |li, _| {
                    if let Some(old) = bound.borrow_mut().take()
                        && old
                            .tile
                            .borrow()
                            .upgrade()
                            .is_some_and(|t| Rc::ptr_eq(&t, &tile))
                    {
                        *old.tile.borrow_mut() = Weak::new();
                    }
                    if let Some(item) = li.item() {
                        let entry = entry_of(&item);
                        *entry.tile.borrow_mut() = Rc::downgrade(&tile);
                        tile.show(&entry);
                        *bound.borrow_mut() = Some(entry);
                        sync(li.position());
                    }
                });
            }
            {
                let li = list_item.downgrade();
                sel.connect_selection_changed(move |_, first, n| {
                    let Some(li) = li.upgrade() else { return };
                    let pos = li.position();
                    if pos != gtk::INVALID_LIST_POSITION && (first..first + n).contains(&pos) {
                        sync(pos);
                    }
                });
            }
            {
                let (li, sel, syncing) = (list_item.downgrade(), sel.downgrade(), syncing.clone());
                tile.checkbox.connect_toggled(move |b| {
                    let (Some(li), Some(sel)) = (li.upgrade(), sel.upgrade()) else {
                        return;
                    };
                    let pos = li.position();
                    if syncing.get() || pos == gtk::INVALID_LIST_POSITION {
                        return;
                    }
                    if b.is_active() {
                        sel.select_item(pos, false);
                    } else {
                        sel.unselect_item(pos);
                    }
                });
            }
        });

        let view = gtk::GridView::builder()
            .model(&selection)
            .factory(&factory)
            .min_columns(1)
            .max_columns(20)
            .enable_rubberband(false)
            .build();
        let widget = gtk::ScrolledWindow::builder()
            .child(&view)
            .vexpand(true)
            .hexpand(true)
            .build();
        widget.add_css_class("photo-grid");

        let grid = Rc::new(Self {
            widget,
            store,
            selection,
            selection_changed: Signal::default(),
        });
        let weak = Rc::downgrade(&grid);
        grid.selection.connect_selection_changed(move |_, _, _| {
            if let Some(grid) = weak.upgrade() {
                grid.selection_changed.emit(&());
            }
        });
        grid
    }

    /// Replace the contents in one splice (one items-changed signal).
    pub fn load(&self, entries: &[Rc<PhotoEntry>]) {
        let items: Vec<glib::BoxedAnyObject> = entries
            .iter()
            .map(|e| glib::BoxedAnyObject::new(e.clone()))
            .collect();
        self.store.splice(0, self.store.n_items(), &items);
    }

    pub fn select_all(&self) {
        self.selection.select_all();
    }

    pub fn deselect_all(&self) {
        self.selection.unselect_all();
    }

    pub fn selected(&self) -> Vec<Rc<PhotoEntry>> {
        let bitset = self.selection.selection();
        (0..bitset.size())
            .filter_map(|i| self.store.item(bitset.nth(i as u32)))
            .map(|item| entry_of(&item))
            .collect()
    }

    pub fn selected_count(&self) -> usize {
        self.selection.selection().size() as usize
    }
}
