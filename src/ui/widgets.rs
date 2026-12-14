//! Sidebar groups, the status strip and the bottom import bar.

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};
use std::rc::Rc;

use adw::prelude::*;
use gtk::gio;

use crate::core::importer::ProgressEvent;
use crate::models::PhotoFile;
use crate::settings::StreamRoute;
use crate::ui::logic::{ImportGate, import_button_label, rename_preview};
use crate::ui::signal::Signal;

/// Open a folder chooser parented to `widget`'s window, starting at `initial`
/// when it still exists; `on_chosen` runs only if the user picks a folder.
fn choose_folder(
    widget: &impl IsA<gtk::Widget>,
    title: &str,
    initial: Option<&Path>,
    on_chosen: impl FnOnce(PathBuf) + 'static,
) {
    let dialog = gtk::FileDialog::builder().title(title).modal(true).build();
    if let Some(dir) = initial.filter(|p| p.is_dir()) {
        dialog.set_initial_folder(Some(&gio::File::for_path(dir)));
    }
    let parent = widget.root().and_downcast::<gtk::Window>();
    dialog.select_folder(parent.as_ref(), gio::Cancellable::NONE, move |result| {
        if let Some(path) = result.ok().and_then(|f| f.path()) {
            on_chosen(path);
        }
    });
}

fn plain_row(title: &str) -> adw::ActionRow {
    // Titles are file paths: never parse them as Pango markup.
    adw::ActionRow::builder()
        .title(title)
        .use_markup(false)
        .build()
}

/// A group with one row showing the chosen folder and a "Choose…" button
/// (Source / Destination). `path_selected` fires only on user choice.
pub struct FolderPickerBar {
    pub widget: adw::PreferencesGroup,
    row: adw::ActionRow,
    empty_title: &'static str,
    path: RefCell<Option<PathBuf>>,
    pub path_selected: Signal<PathBuf>,
}

impl FolderPickerBar {
    pub fn new(
        group_title: &str,
        button_label: &str,
        empty_title: &'static str,
        dialog_title: &'static str,
    ) -> Rc<Self> {
        let widget = adw::PreferencesGroup::builder().title(group_title).build();
        let row = plain_row(empty_title);
        let button = gtk::Button::builder()
            .label(button_label)
            .valign(gtk::Align::Center)
            .build();
        row.add_suffix(&button);
        widget.add(&row);
        let bar = Rc::new(Self {
            widget,
            row,
            empty_title,
            path: RefCell::default(),
            path_selected: Signal::default(),
        });
        let weak = Rc::downgrade(&bar);
        button.connect_clicked(move |button| {
            let Some(bar) = weak.upgrade() else { return };
            let initial = bar.path();
            let weak = Rc::downgrade(&bar);
            choose_folder(button, dialog_title, initial.as_deref(), move |path| {
                if let Some(bar) = weak.upgrade() {
                    bar.set_path(Some(path.clone()));
                    bar.path_selected.emit(&path);
                }
            });
        });
        bar
    }

    pub fn source() -> Rc<Self> {
        Self::new(
            "Source",
            "Choose Source…",
            "No source selected",
            "Select Source Folder",
        )
    }

    pub fn destination() -> Rc<Self> {
        Self::new(
            "Destination",
            "Choose Destination…",
            "No destination selected",
            "Select Destination Folder",
        )
    }

    pub fn path(&self) -> Option<PathBuf> {
        self.path.borrow().clone()
    }

    pub fn set_path(&self, path: Option<PathBuf>) {
        let title = path
            .as_ref()
            .map_or_else(|| self.empty_title.to_string(), |p| p.display().to_string());
        *self.path.borrow_mut() = path;
        self.row.set_title(&title);
    }
}

/// Pattern entry with a live preview for the first scanned file.
pub struct RenameBar {
    pub widget: adw::PreferencesGroup,
    entry: gtk::Entry,
    preview: gtk::Label,
    sample: RefCell<Option<PhotoFile>>,
    pub pattern_changed: Signal<String>,
}

impl RenameBar {
    pub fn new() -> Rc<Self> {
        let widget = adw::PreferencesGroup::builder()
            .title("Rename Pattern")
            .build();
        let row = adw::ActionRow::new();
        let entry = gtk::Entry::builder()
            .hexpand(true)
            .valign(gtk::Align::Center)
            .placeholder_text("{year}/{year}-{month}-{day}/{original}")
            .build();
        let preview = gtk::Label::builder()
            .label(crate::ui::logic::NO_PREVIEW)
            .xalign(0.0)
            .valign(gtk::Align::Center)
            .build();
        preview.add_css_class("dim-label");
        preview.add_css_class("caption");
        row.add_prefix(&entry);
        row.add_suffix(&preview);
        widget.add(&row);
        let bar = Rc::new(Self {
            widget,
            entry,
            preview,
            sample: RefCell::default(),
            pattern_changed: Signal::default(),
        });
        let weak = Rc::downgrade(&bar);
        bar.entry.connect_changed(move |entry| {
            if let Some(bar) = weak.upgrade() {
                bar.refresh();
                bar.pattern_changed.emit(&entry.text().to_string());
            }
        });
        bar
    }

    pub fn pattern(&self) -> String {
        self.entry.text().into()
    }

    /// Fires `pattern_changed`, like a user edit.
    pub fn set_pattern(&self, pattern: &str) {
        self.entry.set_text(pattern);
    }

    pub fn set_sample(&self, sample: Option<PhotoFile>) {
        *self.sample.borrow_mut() = sample;
        self.refresh();
    }

    fn refresh(&self) {
        let (text, invalid) = rename_preview(&self.pattern(), self.sample.borrow().as_ref());
        if invalid {
            self.entry.add_css_class("error");
        } else {
            self.entry.remove_css_class("error");
        }
        self.preview.set_text(&text);
    }
}

/// Optional separate destination for one stream (RAW / Video): an enable
/// switch and, when on, a folder row. `route_changed` fires on user edits only.
pub struct StreamRouteBar {
    pub widget: adw::PreferencesGroup,
    switch: gtk::Switch,
    dest_row: adw::ActionRow,
    path: RefCell<Option<PathBuf>>,
    loading: Cell<bool>,
    pub route_changed: Signal<()>,
}

impl StreamRouteBar {
    pub fn new(title: &str, enable_label: &str, dialog_title: &'static str) -> Rc<Self> {
        let widget = adw::PreferencesGroup::builder().title(title).build();
        let enable_row = adw::ActionRow::builder().title(enable_label).build();
        let switch = gtk::Switch::builder().valign(gtk::Align::Center).build();
        enable_row.add_suffix(&switch);
        enable_row.set_activatable_widget(Some(&switch));
        widget.add(&enable_row);

        let dest_row = plain_row("No folder selected");
        dest_row.add_css_class("property");
        let choose = gtk::Button::builder()
            .label("Choose Folder…")
            .valign(gtk::Align::Center)
            .build();
        dest_row.add_suffix(&choose);
        dest_row.set_visible(false);
        widget.add(&dest_row);

        let bar = Rc::new(Self {
            widget,
            switch,
            dest_row,
            path: RefCell::default(),
            loading: Cell::new(false),
            route_changed: Signal::default(),
        });
        let weak = Rc::downgrade(&bar);
        bar.switch.connect_active_notify(move |switch| {
            let Some(bar) = weak.upgrade() else { return };
            bar.dest_row.set_visible(switch.is_active());
            if !bar.loading.get() {
                bar.route_changed.emit(&());
            }
        });
        let weak = Rc::downgrade(&bar);
        choose.connect_clicked(move |button| {
            let Some(bar) = weak.upgrade() else { return };
            let initial = bar.path.borrow().clone();
            let weak = Rc::downgrade(&bar);
            choose_folder(button, dialog_title, initial.as_deref(), move |path| {
                if let Some(bar) = weak.upgrade() {
                    bar.set_path(Some(path));
                    bar.route_changed.emit(&());
                }
            });
        });
        bar
    }

    pub fn raw() -> Rc<Self> {
        Self::new(
            "RAW Files",
            "Send RAW files to a separate folder",
            "Select RAW Destination Folder",
        )
    }

    pub fn video() -> Rc<Self> {
        Self::new(
            "Video Files",
            "Send video files to a separate folder",
            "Select Video Destination Folder",
        )
    }

    fn set_path(&self, path: Option<PathBuf>) {
        let title = path.as_ref().map_or_else(
            || "No folder selected".to_string(),
            |p| p.display().to_string(),
        );
        *self.path.borrow_mut() = path;
        self.dest_row.set_title(&title);
    }

    pub fn to_route(&self) -> StreamRoute {
        StreamRoute {
            enabled: self.switch.is_active(),
            destination: self
                .path
                .borrow()
                .as_ref()
                .map(|p| p.display().to_string())
                .unwrap_or_default(),
        }
    }

    /// Restore persisted state without firing `route_changed`.
    pub fn set_state(&self, route: &StreamRoute) {
        self.loading.set(true);
        self.switch.set_active(route.enabled);
        if !route.destination.is_empty() {
            self.set_path(Some(PathBuf::from(&route.destination)));
        }
        self.dest_row.set_visible(route.enabled);
        self.loading.set(false);
    }

    /// The configured separate folder, if this stream is routed.
    pub fn destination(&self) -> Option<PathBuf> {
        if self.switch.is_active() {
            self.path.borrow().clone()
        } else {
            None
        }
    }

    /// An enabled stream needs a folder; a disabled one is always fine.
    pub fn is_valid(&self) -> bool {
        !self.switch.is_active() || self.path.borrow().is_some()
    }
}

/// One line of text above a progress bar; hidden when idle.
pub struct ScanStatus {
    pub widget: gtk::Box,
    label: gtk::Label,
    bar: gtk::ProgressBar,
}

impl ScanStatus {
    pub fn new() -> Self {
        let widget = gtk::Box::new(gtk::Orientation::Vertical, 4);
        widget.add_css_class("scan-status");
        let label = gtk::Label::builder().xalign(0.0).build();
        label.add_css_class("dim-label");
        let bar = gtk::ProgressBar::new();
        widget.append(&label);
        widget.append(&bar);
        widget.set_visible(false);
        Self { widget, label, bar }
    }

    /// Unknown total (still walking the folder): pulse the bar.
    pub fn show_indeterminate(&self, text: &str) {
        self.label.set_text(text);
        self.bar.pulse();
        self.widget.set_visible(true);
    }

    pub fn show_progress(&self, text: &str, fraction: f64) {
        self.label.set_text(text);
        self.bar.set_fraction(fraction.clamp(0.0, 1.0));
        self.widget.set_visible(true);
    }

    pub fn hide(&self) {
        self.widget.set_visible(false);
    }
}

/// Bottom bar: Copy/Move toggle, Import button, and progress while importing.
pub struct ImportBar {
    pub widget: adw::PreferencesGroup,
    copy_button: gtk::ToggleButton,
    move_button: gtk::ToggleButton,
    stack: gtk::Stack,
    progress: gtk::ProgressBar,
    progress_label: gtk::Label,
    import_button: gtk::Button,
    gate: Cell<ImportGate>,
    pub import_requested: Signal<()>,
    pub move_mode_changed: Signal<bool>,
}

impl ImportBar {
    pub fn new() -> Rc<Self> {
        let widget = adw::PreferencesGroup::builder().title("Import").build();
        let mode_box = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        mode_box.add_css_class("linked");
        let copy_button = gtk::ToggleButton::builder()
            .label("Copy")
            .active(true)
            .build();
        let move_button = gtk::ToggleButton::builder()
            .label("Move")
            .group(&copy_button)
            .build();
        mode_box.append(&copy_button);
        mode_box.append(&move_button);

        let progress_box = gtk::Box::new(gtk::Orientation::Vertical, 2);
        let progress = gtk::ProgressBar::builder().show_text(true).build();
        let progress_label = gtk::Label::builder().xalign(0.0).build();
        progress_label.add_css_class("dim-label");
        progress_label.add_css_class("caption");
        progress_box.append(&progress);
        progress_box.append(&progress_label);

        let stack = gtk::Stack::new();
        stack.add_named(&mode_box, Some("mode"));
        stack.add_named(&progress_box, Some("progress"));
        stack.set_visible_child_name("mode");

        let row = adw::ActionRow::new();
        row.add_prefix(&stack);
        let import_button = gtk::Button::builder().valign(gtk::Align::Center).build();
        import_button.add_css_class("suggested-action");
        row.add_suffix(&import_button);
        widget.add(&row);

        let bar = Rc::new(Self {
            widget,
            copy_button,
            move_button,
            stack,
            progress,
            progress_label,
            import_button,
            gate: Cell::new(ImportGate {
                streams_ready: true,
                details_ready: true,
                ..Default::default()
            }),
            import_requested: Signal::default(),
            move_mode_changed: Signal::default(),
        });
        // Only Move's toggle is watched, so one switch emits once.
        let weak = Rc::downgrade(&bar);
        bar.move_button.connect_toggled(move |b| {
            if let Some(bar) = weak.upgrade() {
                bar.move_mode_changed.emit(&b.is_active());
            }
        });
        let weak = Rc::downgrade(&bar);
        bar.import_button.connect_clicked(move |_| {
            if let Some(bar) = weak.upgrade() {
                bar.import_requested.emit(&());
            }
        });
        bar.refresh();
        bar
    }

    /// Change one gate input and refresh the button.
    pub fn update_gate(&self, change: impl FnOnce(&mut ImportGate)) {
        let mut gate = self.gate.get();
        change(&mut gate);
        self.gate.set(gate);
        self.refresh();
    }

    pub fn move_mode(&self) -> bool {
        self.move_button.is_active()
    }

    pub fn set_move_mode(&self, value: bool) {
        if value {
            self.move_button.set_active(true)
        } else {
            self.copy_button.set_active(true)
        }
    }

    pub fn start_progress(&self, total: usize) {
        self.progress.set_fraction(0.0);
        self.progress.set_text(Some(&format!("0 / {total}")));
        self.progress_label.set_text("");
        self.stack.set_visible_child_name("progress");
        self.update_gate(|g| g.importing = true);
    }

    pub fn update_progress(&self, event: &ProgressEvent) {
        let fraction = if event.total == 0 {
            0.0
        } else {
            event.current as f64 / event.total as f64
        };
        self.progress.set_fraction(fraction);
        self.progress
            .set_text(Some(&format!("{} / {}", event.current, event.total)));
        let verb = if self.move_mode() {
            "Moving"
        } else {
            "Copying"
        };
        self.progress_label
            .set_text(&format!("{verb}: {}", event.current_file));
    }

    pub fn end_progress(&self) {
        self.stack.set_visible_child_name("mode");
        self.update_gate(|g| g.importing = false);
    }

    fn refresh(&self) {
        let gate = self.gate.get();
        self.import_button
            .set_label(&import_button_label(gate.selected));
        self.import_button.set_sensitive(gate.ready());
    }
}
