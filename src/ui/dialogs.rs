//! Conflict dialogs and simple alerts.

use std::cell::Cell;
use std::path::Path;
use std::rc::Rc;

use adw::prelude::*;
use gtk::gdk;

use crate::models::{ConflictPolicy, PhotoFile};
use crate::ui::logic::{CompareDecision, natural_size};
use crate::ui::signal::Signal;

/// A message with buttons in the given order; `on_response` gets the chosen
/// id. `close` is both the default and the Escape/close response.
pub fn alert(
    parent: &impl IsA<gtk::Widget>,
    heading: &str,
    body: &str,
    responses: &[(&str, &str)],
    close: &str,
    suggested: Option<&str>,
    on_response: impl Fn(&str) + 'static,
) {
    let dialog = adw::AlertDialog::new(Some(heading), Some(body));
    for (id, label) in responses {
        dialog.add_response(id, label);
    }
    if let Some(id) = suggested {
        dialog.set_response_appearance(id, adw::ResponseAppearance::Suggested);
    }
    dialog.set_default_response(Some(close));
    dialog.set_close_response(close);
    dialog.connect_response(None, move |_, response| on_response(response));
    dialog.present(Some(parent));
}

const POLICY_OPTIONS: [(ConflictPolicy, &str, &str); 4] = [
    (
        ConflictPolicy::OverwriteAll,
        "Overwrite all",
        "Replace every conflicting file.",
    ),
    (
        ConflictPolicy::SkipAll,
        "Skip all",
        "Keep existing files; do not transfer conflicting sources. (Move mode: sources for skipped files are NOT deleted.)",
    ),
    (
        ConflictPolicy::KeepBoth,
        "Keep both",
        "Append _1, _2 to new files to keep both versions.",
    ),
    (
        ConflictPolicy::DecideEach,
        "Decide each",
        "Review each conflict individually.",
    ),
];

/// Ask how to handle `count` existing destination files. `on_done` gets
/// `Some(policy)` on Continue, `None` on Cancel. Always defaults to Decide each.
pub fn choose_policy(
    parent: &impl IsA<gtk::Widget>,
    count: usize,
    on_done: impl Fn(Option<ConflictPolicy>) + 'static,
) {
    let dialog = adw::AlertDialog::new(
        Some("Destination Conflicts"),
        Some(&format!(
            "{count} files already exist at the destination.\nHow do you want to proceed?"
        )),
    );
    let content = gtk::Box::new(gtk::Orientation::Vertical, 8);
    let mut radios: Vec<(ConflictPolicy, gtk::CheckButton)> = Vec::new();
    for (policy, label, subtitle) in POLICY_OPTIONS {
        let radio = gtk::CheckButton::with_label(label);
        if let Some((_, leader)) = radios.first() {
            radio.set_group(Some(leader));
        }
        let sub = gtk::Label::builder()
            .label(subtitle)
            .xalign(0.0)
            .wrap(true)
            .margin_start(24)
            .build();
        sub.add_css_class("dim-label");
        sub.add_css_class("caption");
        let row = gtk::Box::new(gtk::Orientation::Vertical, 2);
        row.append(&radio);
        row.append(&sub);
        content.append(&row);
        radios.push((policy, radio));
    }
    radios
        .iter()
        .find(|(p, _)| *p == ConflictPolicy::DecideEach)
        .unwrap()
        .1
        .set_active(true);
    dialog.set_extra_child(Some(&content));
    dialog.add_response("cancel", "Cancel");
    dialog.add_response("continue", "Continue");
    dialog.set_default_response(Some("continue"));
    dialog.set_close_response("cancel");
    dialog.set_response_appearance("continue", adw::ResponseAppearance::Suggested);
    dialog.connect_response(None, move |_, response| {
        let chosen = radios.iter().find(|(_, r)| r.is_active()).map(|(p, _)| *p);
        on_done(if response == "continue" { chosen } else { None });
    });
    dialog.present(Some(parent));
}

struct ComparePane {
    widget: gtk::Box,
    stack: gtk::Stack,
    picture: gtk::Picture,
    icon: gtk::Image,
    size: gtk::Label,
    date: gtk::Label,
    path: gtk::Label,
}

impl ComparePane {
    fn new(heading: &str) -> Self {
        let widget = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let title = gtk::Label::builder().label(heading).xalign(0.0).build();
        title.add_css_class("heading");
        widget.append(&title);
        let stack = gtk::Stack::new();
        let picture = gtk::Picture::builder()
            .can_shrink(true)
            .content_fit(gtk::ContentFit::Contain)
            .build();
        picture.set_size_request(200, 200);
        stack.add_named(&picture, Some("picture"));
        let icon = gtk::Image::builder().pixel_size(96).build();
        icon.set_size_request(200, 200);
        icon.add_css_class("dim-label");
        stack.add_named(&icon, Some("icon"));
        widget.append(&stack);
        let size = gtk::Label::builder().xalign(0.0).build();
        let date = gtk::Label::builder().xalign(0.0).build();
        let path = gtk::Label::builder()
            .xalign(0.0)
            .wrap(true)
            .selectable(true)
            .max_width_chars(40)
            .build();
        widget.append(&size);
        widget.append(&date);
        widget.append(&path);
        Self {
            widget,
            stack,
            picture,
            icon,
            size,
            date,
            path,
        }
    }

    fn populate(&self, path: &Path, is_video: bool, texture: Option<&gdk::Texture>) {
        if is_video {
            self.icon.set_icon_name(Some("video-x-generic-symbolic"));
            self.stack.set_visible_child_name("icon");
        } else if let Some(texture) = texture {
            self.picture.set_paintable(Some(texture));
            self.stack.set_visible_child_name("picture");
        } else {
            self.icon.set_icon_name(Some("image-missing"));
            self.stack.set_visible_child_name("icon");
        }
        let meta = std::fs::metadata(path).ok();
        let size = meta
            .as_ref()
            .map_or_else(|| "—".into(), |m| natural_size(m.len()));
        let date = meta.and_then(|m| m.modified().ok()).map_or_else(
            || "—".into(),
            |t| {
                chrono::DateTime::<chrono::Local>::from(t)
                    .format("%Y-%m-%d %H:%M")
                    .to_string()
            },
        );
        self.size.set_text(&format!("Size: {size}"));
        self.date.set_text(&format!("Date: {date}"));
        self.path.set_text(&format!("Path: {}", path.display()));
    }
}

/// Per-file "file exists" comparison, reused for each conflict in turn.
pub struct CompareDialog {
    window: adw::Window,
    source: ComparePane,
    dest: ComparePane,
    total: usize,
    /// Set while closing from code, so only a user close counts as Cancel.
    closing: Cell<bool>,
    pub decision: Signal<CompareDecision>,
    pub cancelled: Signal<()>,
}

impl CompareDialog {
    pub fn new(parent: &impl IsA<gtk::Window>, total: usize) -> Rc<Self> {
        let window = adw::Window::builder()
            .transient_for(parent)
            .modal(true)
            .default_width(560)
            .default_height(480)
            .build();
        let root = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .spacing(12)
            .margin_top(12)
            .margin_bottom(12)
            .margin_start(12)
            .margin_end(12)
            .build();
        let toolbar = adw::ToolbarView::new();
        toolbar.add_top_bar(&adw::HeaderBar::new());
        toolbar.set_content(Some(&root));
        window.set_content(Some(&toolbar));

        let panes = gtk::Box::builder()
            .orientation(gtk::Orientation::Horizontal)
            .spacing(24)
            .homogeneous(true)
            .build();
        let source = ComparePane::new("SOURCE");
        let dest = ComparePane::new("DESTINATION");
        panes.append(&source.widget);
        panes.append(&dest.widget);
        root.append(&panes);

        let dialog = Rc::new(Self {
            window,
            source,
            dest,
            total,
            closing: Cell::new(false),
            decision: Signal::default(),
            cancelled: Signal::default(),
        });
        for row in [
            [
                ("Skip", CompareDecision::Skip, false),
                ("Overwrite", CompareDecision::Overwrite, true),
            ],
            [
                (
                    "Skip All Remaining",
                    CompareDecision::SkipAllRemaining,
                    false,
                ),
                (
                    "Overwrite All Remaining",
                    CompareDecision::OverwriteAllRemaining,
                    true,
                ),
            ],
        ] {
            let buttons = gtk::Box::builder()
                .orientation(gtk::Orientation::Horizontal)
                .spacing(12)
                .homogeneous(true)
                .build();
            for (label, decision, destructive) in row {
                let button = gtk::Button::with_label(label);
                if destructive {
                    button.add_css_class("destructive-action");
                }
                let weak = Rc::downgrade(&dialog);
                button.connect_clicked(move |_| {
                    if let Some(d) = weak.upgrade() {
                        d.decision.emit(&decision);
                    }
                });
                buttons.append(&button);
            }
            root.append(&buttons);
        }
        let weak = Rc::downgrade(&dialog);
        dialog.window.connect_close_request(move |_| {
            if let Some(d) = weak.upgrade()
                && !d.closing.get()
            {
                d.cancelled.emit(&());
            }
            gtk::glib::Propagation::Proceed
        });
        dialog
    }

    pub fn show_pair(
        &self,
        source: &PhotoFile,
        source_thumb: Option<&gdk::Texture>,
        dest: &Path,
        dest_thumb: Option<&gdk::Texture>,
        index: usize,
    ) {
        let name = source
            .path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy();
        self.window.set_title(Some(&format!(
            "File Exists: {name} — {index} of {}",
            self.total
        )));
        self.source
            .populate(&source.path, source.is_video, source_thumb);
        // The destination keeps the source's extension, so video ⇒ video.
        self.dest.populate(dest, source.is_video, dest_thumb);
    }

    pub fn present(&self) {
        self.window.present();
    }

    /// Close without counting as Cancel.
    pub fn finish(&self) {
        self.closing.set(true);
        self.window.close();
    }
}
