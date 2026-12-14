//! Main window: layout, state machine, and dispatch of worker results.
//!
//! Rule: never hold a `RefCell` borrow of window state across a GTK call —
//! GTK may emit a signal synchronously that re-enters the window.

use std::cell::{Cell, RefCell};
use std::path::{Path, PathBuf};
use std::rc::{Rc, Weak};
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use adw::prelude::*;

use crate::core::{conflicts, ejector, importer, metadata, scanner, thumbnailer};
use crate::models::{ConflictPolicy, ImportConfig, PhotoFile, PlannedFile};
use crate::settings::{self, AppSettings};
use crate::ui::dialogs::{self, CompareDialog};
use crate::ui::grid::{PhotoEntry, PhotoGrid, ThumbState, texture_from};
use crate::ui::logic::{CompareQueue, LoadProgress, WindowState, completion_text, thousands};
use crate::ui::widgets::{FolderPickerBar, ImportBar, RenameBar, ScanStatus, StreamRouteBar};
use crate::ui::workers::{self, Msg, Pool, Sender};

struct Compare {
    dialog: Rc<CompareDialog>,
    queue: CompareQueue,
}

pub struct MainWindow {
    pub window: adw::ApplicationWindow,
    source_bar: Rc<FolderPickerBar>,
    dest_bar: Rc<FolderPickerBar>,
    rename_bar: Rc<RenameBar>,
    raw_bar: Rc<StreamRouteBar>,
    video_bar: Rc<StreamRouteBar>,
    grid: Rc<PhotoGrid>,
    import_bar: Rc<ImportBar>,
    scan_status: ScanStatus,
    selection_label: gtk::Label,
    select_buttons: [gtk::Button; 2],

    settings: RefCell<AppSettings>,
    /// Working destination; persisted only once an import completes, so the
    /// remembered folder is always the last one actually imported to.
    destination: RefCell<String>,
    state: Cell<WindowState>,
    entries: RefCell<Vec<Rc<PhotoEntry>>>,
    progress: Cell<LoadProgress>,
    /// Bumped by every new scan/reset; workers skip jobs from older ones.
    generation: Arc<AtomicU64>,
    pending: RefCell<Option<(Vec<PlannedFile>, ImportConfig)>>,
    compare: RefCell<Option<Compare>>,

    tx: Sender,
    thumbs: Pool,
    previews: Pool,
    metadata: Pool,
}

impl MainWindow {
    pub fn new(app: &adw::Application, settings: AppSettings) -> Rc<Self> {
        let window = adw::ApplicationWindow::builder()
            .application(app)
            .title("Photo Importer")
            .default_width(1200)
            .default_height(800)
            .build();
        let (tx, rx) = async_channel::unbounded();
        let select_all = gtk::Button::with_label("Select All");
        let select_none = gtk::Button::with_label("Select None");
        let this = Rc::new(Self {
            window,
            source_bar: FolderPickerBar::source(),
            dest_bar: FolderPickerBar::destination(),
            rename_bar: RenameBar::new(),
            raw_bar: StreamRouteBar::raw(),
            video_bar: StreamRouteBar::video(),
            grid: PhotoGrid::new(),
            import_bar: ImportBar::new(),
            scan_status: ScanStatus::new(),
            selection_label: gtk::Label::builder().xalign(0.0).hexpand(true).build(),
            select_buttons: [select_all, select_none],
            destination: RefCell::new(settings.destination.clone()),
            settings: RefCell::new(settings),
            state: Cell::new(WindowState::Idle),
            entries: RefCell::default(),
            progress: Cell::default(),
            generation: Arc::default(),
            pending: RefCell::default(),
            compare: RefCell::default(),
            tx,
            thumbs: Pool::new("thumb", workers::thumbnail_workers()),
            previews: Pool::new("preview", workers::PREVIEW_WORKERS),
            metadata: Pool::new("metadata", workers::METADATA_WORKERS),
        });
        this.build_layout();
        this.connect_signals();
        this.restore_from_settings();
        this.apply_state(WindowState::Idle);
        this.update_selection_label();

        // Drain worker results on the main loop; update derived UI once per wakeup.
        let weak = Rc::downgrade(&this);
        gtk::glib::spawn_future_local(async move {
            while let Ok(msg) = rx.recv().await {
                let Some(this) = weak.upgrade() else { break };
                this.handle(msg);
                while let Ok(msg) = rx.try_recv() {
                    this.handle(msg);
                }
                this.update_progress();
                this.refresh_ready_state();
            }
        });
        this
    }

    fn build_layout(&self) {
        let settings_box = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .spacing(12)
            .margin_top(12)
            .margin_bottom(12)
            .margin_start(12)
            .margin_end(12)
            .build();
        settings_box.append(&self.source_bar.widget);
        settings_box.append(&self.dest_bar.widget);
        settings_box.append(&self.rename_bar.widget);
        settings_box.append(&self.raw_bar.widget);
        settings_box.append(&self.video_bar.widget);
        let sidebar = gtk::ScrolledWindow::builder()
            .child(&settings_box)
            .hscrollbar_policy(gtk::PolicyType::Never)
            .vscrollbar_policy(gtk::PolicyType::Automatic)
            .width_request(360)
            .build();

        let toolbar = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        toolbar.append(&self.selection_label);
        for button in &self.select_buttons {
            toolbar.append(button);
        }
        let grid_area = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .spacing(6)
            .margin_top(12)
            .margin_bottom(12)
            .margin_start(12)
            .margin_end(12)
            .hexpand(true)
            .vexpand(true)
            .build();
        grid_area.append(&toolbar);
        grid_area.append(&self.scan_status.widget);
        grid_area.append(&self.grid.widget);

        let body = gtk::Box::builder()
            .orientation(gtk::Orientation::Horizontal)
            .vexpand(true)
            .build();
        body.append(&sidebar);
        body.append(&gtk::Separator::new(gtk::Orientation::Vertical));
        body.append(&grid_area);

        let bar = &self.import_bar.widget;
        bar.set_margin_top(6);
        bar.set_margin_bottom(12);
        bar.set_margin_start(12);
        bar.set_margin_end(12);

        let root = gtk::Box::new(gtk::Orientation::Vertical, 0);
        root.append(&adw::HeaderBar::new());
        root.append(&body);
        root.append(&gtk::Separator::new(gtk::Orientation::Horizontal));
        root.append(bar);
        self.window.set_content(Some(&root));
    }

    fn connect_signals(self: &Rc<Self>) {
        fn with(
            this: &Rc<MainWindow>,
            f: impl Fn(&Rc<MainWindow>) + 'static,
        ) -> impl Fn() + 'static {
            let weak: Weak<MainWindow> = Rc::downgrade(this);
            move || {
                if let Some(this) = weak.upgrade() {
                    f(&this);
                }
            }
        }
        let on = with(self, |w| w.grid.select_all());
        self.select_buttons[0].connect_clicked(move |_| on());
        let on = with(self, |w| w.grid.deselect_all());
        self.select_buttons[1].connect_clicked(move |_| on());

        let weak = Rc::downgrade(self);
        self.source_bar.path_selected.connect(move |path| {
            if let Some(w) = weak.upgrade() {
                w.start_scan(path.clone());
            }
        });
        let weak = Rc::downgrade(self);
        self.dest_bar.path_selected.connect(move |path| {
            if let Some(w) = weak.upgrade() {
                *w.destination.borrow_mut() = path.display().to_string();
                w.import_bar.update_gate(|g| g.has_destination = true);
                w.refresh_ready_state();
            }
        });
        let weak = Rc::downgrade(self);
        self.rename_bar.pattern_changed.connect(move |pattern| {
            if let Some(w) = weak.upgrade() {
                w.settings.borrow_mut().pattern = pattern.clone();
                w.save_settings();
                let has = !pattern.is_empty();
                w.import_bar.update_gate(|g| g.has_pattern = has);
                w.refresh_ready_state();
            }
        });
        for bar in [&self.raw_bar, &self.video_bar] {
            let on = with(self, |w| {
                let (raw, video) = (w.raw_bar.to_route(), w.video_bar.to_route());
                {
                    let mut s = w.settings.borrow_mut();
                    s.raw = raw;
                    s.video = video;
                }
                w.save_settings();
                let ready = w.streams_ready();
                w.import_bar.update_gate(|g| g.streams_ready = ready);
                w.refresh_ready_state();
            });
            bar.route_changed.connect(move |_| on());
        }
        let on = with(self, |w| {
            w.update_selection_label();
            w.refresh_ready_state();
        });
        self.grid.selection_changed.connect(move |_| on());
        let on = with(self, |w| w.on_import_requested());
        self.import_bar.import_requested.connect(move |_| on());
        let weak = Rc::downgrade(self);
        self.import_bar.move_mode_changed.connect(move |value| {
            if let Some(w) = weak.upgrade() {
                w.settings.borrow_mut().move_mode = *value;
                w.save_settings();
            }
        });
    }

    fn restore_from_settings(&self) {
        let s = self.settings.borrow().clone();
        if !s.destination.is_empty() {
            self.dest_bar.set_path(Some(PathBuf::from(&s.destination)));
        }
        self.rename_bar.set_pattern(&s.pattern);
        self.raw_bar.set_state(&s.raw);
        self.video_bar.set_state(&s.video);
        self.import_bar.set_move_mode(s.move_mode);
        let streams = self.streams_ready();
        self.import_bar.update_gate(|g| {
            g.has_destination = !s.destination.is_empty();
            g.has_pattern = !s.pattern.is_empty();
            g.streams_ready = streams;
        });
    }

    fn save_settings(&self) {
        let s = self.settings.borrow().clone();
        if let Err(e) = settings::save(&s) {
            log::warn!("settings: save failed: {e}");
        }
    }

    // ===== state machine =====

    fn transition(&self, state: WindowState) {
        log::debug!("state: {:?} -> {state:?}", self.state.get());
        self.state.set(state);
        self.apply_state(state);
    }

    /// The one place that maps state to widget sensitivity.
    fn apply_state(&self, state: WindowState) {
        let inputs = state.inputs_enabled();
        for w in [
            self.source_bar.widget.upcast_ref::<gtk::Widget>(),
            self.dest_bar.widget.upcast_ref(),
            self.rename_bar.widget.upcast_ref(),
            self.raw_bar.widget.upcast_ref(),
            self.video_bar.widget.upcast_ref(),
            self.grid.widget.upcast_ref(),
            self.select_buttons[0].upcast_ref(),
            self.select_buttons[1].upcast_ref(),
        ] {
            w.set_sensitive(inputs);
        }
        self.import_bar
            .widget
            .set_sensitive(state != WindowState::ConflictReview);
    }

    fn streams_ready(&self) -> bool {
        self.raw_bar.is_valid() && self.video_bar.is_valid()
    }

    fn refresh_ready_state(&self) {
        let state = self.state.get();
        if matches!(
            state,
            WindowState::ConflictReview | WindowState::Importing | WindowState::Complete
        ) {
            return;
        }
        let ready = self.grid.selected_count() > 0
            && self.progress.get().details_ready()
            && !self.destination.borrow().is_empty()
            && !self.settings.borrow().pattern.is_empty()
            && self.streams_ready()
            && state != WindowState::Idle;
        if ready {
            self.transition(WindowState::ReadyToImport);
        } else if state == WindowState::ReadyToImport {
            self.transition(WindowState::Scanned);
        }
    }

    fn update_selection_label(&self) {
        let selected = self.grid.selected_count();
        let total = self.entries.borrow().len();
        self.selection_label
            .set_text(&format!("{selected} of {total} selected"));
        self.import_bar.update_gate(|g| g.selected = selected);
    }

    fn update_progress(&self) {
        let progress = self.progress.get();
        let details = progress.details_ready();
        self.import_bar.update_gate(|g| g.details_ready = details);
        if self.state.get() == WindowState::Importing {
            return;
        }
        match progress.status() {
            Some((text, fraction)) => self.scan_status.show_progress(&text, fraction),
            None => self.scan_status.hide(),
        }
    }

    // ===== scan =====

    /// Invalidate in-flight work and clear progress; returns the new generation.
    fn begin_generation(&self) -> u64 {
        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        self.thumbs.clear();
        self.previews.clear();
        self.metadata.clear();
        self.progress.set(LoadProgress::default());
        generation
    }

    fn is_current(&self, generation: u64) -> bool {
        self.generation.load(Ordering::SeqCst) == generation
    }

    /// Show `source` as the chosen folder and scan it (as if picked by the user).
    pub fn open_source(&self, source: PathBuf) {
        self.source_bar.set_path(Some(source.clone()));
        self.start_scan(source);
    }

    fn start_scan(&self, source: PathBuf) {
        let generation = self.begin_generation();
        self.entries.borrow_mut().clear();
        self.grid.load(&[]);
        self.rename_bar.set_sample(None);
        self.update_selection_label();
        self.scan_status.show_indeterminate("Scanning for files…");
        let tx = self.tx.clone();
        std::thread::spawn(move || {
            let paths = scanner::scan(&source, |count| {
                let _ = tx.send_blocking(Msg::ScanFound { generation, count });
            });
            let _ = tx.send_blocking(Msg::ScanDone { generation, paths });
        });
    }

    fn handle(self: &Rc<Self>, msg: Msg) {
        match msg {
            Msg::ScanFound { generation, count } if self.is_current(generation) => {
                self.scan_status
                    .show_indeterminate(&format!("Scanning… {} files found", thousands(count)));
            }
            Msg::ScanDone { generation, paths } if self.is_current(generation) => {
                self.on_scan_done(generation, paths)
            }
            Msg::Metadata {
                generation,
                index,
                metadata,
            } if self.is_current(generation) => {
                let Some(entry) = self.entry(index) else {
                    return;
                };
                entry.file.borrow_mut().metadata = metadata;
                entry.refresh();
                let mut p = self.progress.get();
                p.meta_done += 1;
                self.progress.set(p);
                if p.details_ready() {
                    // Details complete: refresh the preview with real EXIF.
                    let sample = self.entry(0).map(|e| e.file.borrow().clone());
                    self.rename_bar.set_sample(sample);
                }
            }
            Msg::Preview {
                generation,
                index,
                image,
            } if self.is_current(generation) => {
                let Some(entry) = self.entry(index) else {
                    return;
                };
                // Never downgrade a full thumbnail that already landed.
                if entry.thumb_state.get() == ThumbState::Loading
                    && entry.thumbnail.borrow().is_none()
                {
                    *entry.thumbnail.borrow_mut() = Some(texture_from(image));
                    entry.refresh();
                }
            }
            Msg::Thumbnail {
                generation,
                index,
                image,
            } if self.is_current(generation) => {
                let Some(entry) = self.entry(index) else {
                    return;
                };
                entry.thumb_state.set(if image.is_some() {
                    ThumbState::Ready
                } else {
                    ThumbState::Error
                });
                if let Some(image) = image {
                    *entry.thumbnail.borrow_mut() = Some(texture_from(image));
                }
                entry.refresh();
                let mut p = self.progress.get();
                p.thumb_done += 1;
                self.progress.set(p);
            }
            Msg::ImportProgress(event) => self.import_bar.update_progress(&event),
            Msg::ImportDone { result, config } => {
                self.import_bar.end_progress();
                self.settings.borrow_mut().destination = config.destination.display().to_string();
                self.save_settings();
                self.transition(WindowState::Complete);
                self.show_completion(&result, &config);
            }
            Msg::EjectDone(result) => {
                let (heading, body) = match &result {
                    Ok(()) => ("Drive Ejected", "The drive is safe to remove."),
                    Err(message) => ("Eject Failed", message.as_str()),
                };
                dialogs::alert(
                    &self.window,
                    heading,
                    body,
                    &[("ok", "OK")],
                    "ok",
                    None,
                    |_| {},
                );
            }
            _ => {} // a superseded scan's result
        }
    }

    fn entry(&self, index: usize) -> Option<Rc<PhotoEntry>> {
        self.entries.borrow().get(index).cloned()
    }

    fn on_scan_done(&self, generation: u64, paths: Vec<PathBuf>) {
        // Show the grid at once with empty metadata; details and thumbnails
        // fill in behind it.
        let entries: Vec<_> = paths
            .into_iter()
            .map(|p| PhotoEntry::new(PhotoFile::new(p)))
            .collect();
        *self.entries.borrow_mut() = entries.clone();
        self.grid.load(&entries);

        let photos: Vec<(usize, PathBuf)> = entries
            .iter()
            .enumerate()
            .filter(|(_, e)| !e.file.borrow().is_video)
            .map(|(i, e)| (i, e.file.borrow().path.clone()))
            .collect();
        for (i, _) in &photos {
            entries[*i].thumb_state.set(ThumbState::Loading);
        }
        self.submit_jobs(generation, &photos);
        self.progress.set(LoadProgress {
            found: entries.len(),
            meta_done: 0,
            meta_total: photos.len(),
            thumb_done: 0,
            thumb_total: photos.len(),
        });

        self.rename_bar
            .set_sample(entries.first().map(|e| e.file.borrow().clone()));
        self.transition(WindowState::Scanned);
        self.update_selection_label();
    }

    /// Queue metadata, instant previews and full thumbnails, top of the grid first.
    fn submit_jobs(&self, generation: u64, photos: &[(usize, PathBuf)]) {
        type Job = Box<dyn FnOnce() + Send>;
        let job = |index: usize, path: &Path, run: fn(&Path, u64, usize) -> Option<Msg>| -> Job {
            let (path, tx, live) = (path.to_path_buf(), self.tx.clone(), self.generation.clone());
            Box::new(move || {
                if live.load(Ordering::SeqCst) != generation {
                    return;
                }
                if let Some(msg) = run(&path, generation, index) {
                    let _ = tx.send_blocking(msg);
                }
            })
        };
        self.metadata.submit_all(photos.iter().map(|(i, p)| {
            job(*i, p, |path, generation, index| {
                Some(Msg::Metadata {
                    generation,
                    index,
                    metadata: metadata::extract(path),
                })
            })
        }));
        self.previews.submit_all(photos.iter().map(|(i, p)| {
            job(*i, p, |path, generation, index| {
                thumbnailer::quick_preview(path).map(|image| Msg::Preview {
                    generation,
                    index,
                    image,
                })
            })
        }));
        self.thumbs.submit_all(photos.iter().map(|(i, p)| {
            job(*i, p, |path, generation, index| {
                let image = thumbnailer::generate(path)
                    .inspect_err(|e| log::warn!("thumbnail failed for {}: {e}", path.display()))
                    .ok();
                Some(Msg::Thumbnail {
                    generation,
                    index,
                    image,
                })
            })
        }));
    }

    // ===== import flow =====

    fn current_config(&self) -> Option<ImportConfig> {
        let destination = self.destination.borrow().clone();
        let s = self.settings.borrow();
        if destination.is_empty() || s.pattern.is_empty() {
            return None;
        }
        Some(ImportConfig {
            destination: destination.into(),
            pattern: s.pattern.clone(),
            move_mode: s.move_mode,
            raw_destination: self.raw_bar.destination(),
            video_destination: self.video_bar.destination(),
        })
    }

    fn on_import_requested(self: &Rc<Self>) {
        let Some(config) = self.current_config() else {
            return;
        };
        let files: Vec<PhotoFile> = self
            .grid
            .selected()
            .iter()
            .map(|e| e.file.borrow().clone())
            .collect();
        if files.is_empty() {
            return;
        }
        if !config.move_mode {
            self.begin_plan(files, config);
            return;
        }
        let body = format!(
            "This will delete {} files from the source after transfer.\nThis cannot be undone.",
            files.len()
        );
        let weak = Rc::downgrade(self);
        let pending = RefCell::new(Some((files, config)));
        dialogs::alert(
            &self.window,
            "Move Files?",
            &body,
            &[("cancel", "Cancel"), ("move", "Move Files")],
            "cancel",
            Some("move"),
            move |response| {
                if let (Some(w), "move", Some((files, config))) =
                    (weak.upgrade(), response, pending.borrow_mut().take())
                {
                    w.begin_plan(files, config);
                }
            },
        );
    }

    fn begin_plan(self: &Rc<Self>, files: Vec<PhotoFile>, config: ImportConfig) {
        let plan = match conflicts::build_plan(&files, &config) {
            Ok(plan) => plan,
            Err(e) => {
                dialogs::alert(
                    &self.window,
                    "Cannot Import",
                    &e.to_string(),
                    &[("ok", "OK")],
                    "ok",
                    None,
                    |_| {},
                );
                return;
            }
        };
        let conflicting: Vec<PathBuf> = conflicts::conflicts(&plan)
            .iter()
            .map(|e| e.photo.path.clone())
            .collect();
        if conflicting.is_empty() {
            self.start_import(plan, config);
            return;
        }
        *self.pending.borrow_mut() = Some((plan, config));
        self.transition(WindowState::ConflictReview);
        let weak = Rc::downgrade(self);
        dialogs::choose_policy(&self.window, conflicting.len(), move |policy| {
            let Some(w) = weak.upgrade() else { return };
            match policy {
                None => w.discard_pending(),
                Some(ConflictPolicy::DecideEach) => w.start_compare(conflicting.clone()),
                Some(policy) => {
                    let Some((mut plan, config)) = w.pending.borrow_mut().take() else {
                        return;
                    };
                    conflicts::apply_policy(&mut plan, policy, &Default::default())
                        .expect("uniform policy");
                    w.start_import(plan, config);
                }
            }
        });
    }

    fn start_compare(self: &Rc<Self>, sources: Vec<PathBuf>) {
        let queue = CompareQueue::new(sources);
        let dialog = CompareDialog::new(&self.window, queue.total());
        let weak = Rc::downgrade(self);
        dialog.decision.connect(move |decision| {
            let Some(w) = weak.upgrade() else { return };
            let done = w
                .compare
                .borrow_mut()
                .as_mut()
                .is_some_and(|c| c.queue.decide(*decision));
            if !done {
                w.show_next_compare();
                return;
            }
            let Some(compare) = w.compare.borrow_mut().take() else {
                return;
            };
            compare.dialog.finish();
            let Some((mut plan, config)) = w.pending.borrow_mut().take() else {
                return;
            };
            let decisions = compare.queue.into_decisions();
            match conflicts::apply_policy(&mut plan, ConflictPolicy::DecideEach, &decisions) {
                Ok(()) => w.start_import(plan, config),
                Err(e) => {
                    log::error!("decide each: {e}");
                    w.discard_pending();
                }
            }
        });
        let weak = Rc::downgrade(self);
        dialog.cancelled.connect(move |_| {
            if let Some(w) = weak.upgrade() {
                w.compare.borrow_mut().take();
                w.discard_pending();
            }
        });
        *self.compare.borrow_mut() = Some(Compare {
            dialog: dialog.clone(),
            queue,
        });
        self.show_next_compare();
        dialog.present();
    }

    fn show_next_compare(&self) {
        let (dialog, source, index) = {
            let compare = self.compare.borrow();
            let Some(c) = compare.as_ref() else { return };
            let Some((source, index)) = c.queue.current() else {
                return;
            };
            (c.dialog.clone(), source.to_path_buf(), index)
        };
        let dest = self.pending.borrow().as_ref().and_then(|(plan, _)| {
            plan.iter()
                .find(|e| e.photo.path == source)
                .map(|e| e.dest.clone())
        });
        let Some(dest) = dest else { return };
        let entry = self
            .entries
            .borrow()
            .iter()
            .find(|e| e.file.borrow().path == source)
            .cloned();
        let file = entry
            .as_ref()
            .map_or_else(|| PhotoFile::new(&source), |e| e.file.borrow().clone());
        let source_thumb = entry.as_ref().and_then(|e| e.thumbnail.borrow().clone());
        // The existing file is on the local destination disk: decode it now.
        let dest_thumb = (!file.is_video)
            .then(|| thumbnailer::generate(&dest).ok())
            .flatten()
            .map(texture_from);
        dialog.show_pair(
            &file,
            source_thumb.as_ref(),
            &dest,
            dest_thumb.as_ref(),
            index,
        );
    }

    fn discard_pending(&self) {
        self.pending.borrow_mut().take();
        self.transition(WindowState::ReadyToImport);
        self.refresh_ready_state();
    }

    fn start_import(&self, plan: Vec<PlannedFile>, config: ImportConfig) {
        // Background thumbnailing must not compete with the copy for the drive.
        self.thumbs.clear();
        self.previews.clear();
        self.scan_status.hide();
        self.transition(WindowState::Importing);
        self.import_bar.start_progress(plan.len());
        let tx = self.tx.clone();
        std::thread::spawn(move || {
            let result = importer::run_import(&plan, &config, |event| {
                let _ = tx.send_blocking(Msg::ImportProgress(event));
            });
            let _ = tx.send_blocking(Msg::ImportDone { result, config });
        });
    }

    fn show_completion(
        self: &Rc<Self>,
        result: &crate::models::ImportResult,
        config: &ImportConfig,
    ) {
        let source = self.source_bar.path();
        let device = source.as_deref().and_then(ejector::find_device);
        let (heading, body) = completion_text(result, config);
        let mut responses = vec![];
        if device.is_some() {
            responses.push(("eject", "Eject Drive"));
        }
        responses.push(("done", "Done"));
        let weak = Rc::downgrade(self);
        dialogs::alert(
            &self.window,
            &heading,
            &body,
            &responses,
            "done",
            None,
            move |response| {
                let Some(w) = weak.upgrade() else { return };
                if let ("eject", Some(source)) = (response, source.clone()) {
                    let tx = w.tx.clone();
                    std::thread::spawn(move || {
                        let _ = tx.send_blocking(Msg::EjectDone(ejector::eject(&source)));
                    });
                }
                // Never leave the window stuck in Complete (all inputs frozen).
                w.reset_to_idle();
            },
        );
    }

    fn reset_to_idle(&self) {
        self.begin_generation();
        self.scan_status.hide();
        self.entries.borrow_mut().clear();
        self.grid.load(&[]);
        self.source_bar.set_path(None);
        self.rename_bar.set_sample(None);
        self.transition(WindowState::Idle);
        self.update_selection_label();
    }

    /// Stop background work (app shutdown).
    pub fn shutdown(&self) {
        self.begin_generation();
    }
}

#[cfg(test)]
mod tests {
    //! Drives the real window on the GTK main loop. Needs a display; skipped
    //! without one. Uses a throwaway HOME so real settings are never touched.

    use super::*;
    use crate::ui::logic::CompareDecision;
    use std::time::{Duration, Instant};

    fn pump_until(what: &str, timeout: Duration, mut done: impl FnMut() -> bool) {
        let ctx = gtk::glib::MainContext::default();
        let start = Instant::now();
        while !done() {
            assert!(start.elapsed() < timeout, "timed out waiting for {what}");
            while ctx.iteration(false) {}
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    fn write_jpeg(path: &Path, shade: u8) {
        let img = image::RgbImage::from_pixel(64, 48, image::Rgb([shade, 100, 50]));
        img.save(path).unwrap();
    }

    #[test]
    fn gtk_end_to_end() {
        if std::env::var_os("WAYLAND_DISPLAY").is_none() && std::env::var_os("DISPLAY").is_none() {
            eprintln!("no display: skipping GTK end-to-end test");
            return;
        }
        let home = tempfile::tempdir().unwrap();
        // SAFETY: the only test that reads HOME (settings::config_path).
        unsafe { std::env::set_var("HOME", home.path()) };
        gtk::init().unwrap();
        adw::init().unwrap();
        let app = adw::Application::builder()
            .application_id("io.github.photo_importer.Test")
            .flags(gtk::gio::ApplicationFlags::NON_UNIQUE)
            .build();
        app.register(gtk::gio::Cancellable::NONE).unwrap();

        let src = home.path().join("card");
        let dst = home.path().join("photos");
        std::fs::create_dir_all(src.join("DCIM")).unwrap();
        for (i, name) in ["a.jpg", "b.JPG", "DCIM/c.jpeg"].iter().enumerate() {
            write_jpeg(&src.join(name), 40 * i as u8);
        }
        std::fs::write(src.join("DCIM/clip.MOV"), b"video bytes").unwrap();
        std::fs::write(src.join("notes.txt"), b"ignored").unwrap();

        let settings = AppSettings {
            destination: dst.display().to_string(),
            pattern: "{original}".into(),
            ..Default::default()
        };
        let w = MainWindow::new(&app, settings);
        w.open_source(src.clone());
        pump_until(
            "scan + details + thumbnails",
            Duration::from_secs(20),
            || {
                let p = w.progress.get();
                w.state.get() == WindowState::Scanned
                    && p.found == 4
                    && p.details_ready()
                    && p.thumb_done == p.thumb_total
            },
        );
        assert_eq!(w.source_bar.path(), Some(src.clone()));
        let thumbs = w
            .entries
            .borrow()
            .iter()
            .filter(|e| e.thumbnail.borrow().is_some())
            .count();
        assert_eq!(thumbs, 3, "every photo gets a thumbnail, the video none");

        w.grid.select_all();
        assert_eq!(w.state.get(), WindowState::ReadyToImport);
        assert_eq!(w.selection_label.text(), "4 of 4 selected");

        // 1) Clean copy import.
        w.on_import_requested();
        pump_until("first import", Duration::from_secs(20), || {
            w.state.get() == WindowState::Complete
        });
        for name in ["a.jpg", "b.JPG", "c.jpeg", "clip.MOV"] {
            assert!(dst.join(name).exists(), "{name} imported");
        }
        assert!(src.join("a.jpg").exists(), "copy mode keeps sources");
        w.reset_to_idle();
        assert_eq!(w.state.get(), WindowState::Idle);
        assert_eq!(w.grid.selected_count(), 0);

        // 2) Re-import: every file now conflicts. Walk Decide each, which the
        //    Python app breaks (its dialog close cleared the pending plan).
        std::fs::write(dst.join("a.jpg"), b"old a").unwrap();
        std::fs::write(dst.join("b.JPG"), b"old b").unwrap();
        w.open_source(src.clone());
        pump_until("rescan", Duration::from_secs(20), || {
            w.state.get() == WindowState::Scanned && w.progress.get().details_ready()
        });
        w.grid.select_all();
        let files: Vec<PhotoFile> = w
            .grid
            .selected()
            .iter()
            .map(|e| e.file.borrow().clone())
            .collect();
        let config = w.current_config().unwrap();
        let plan = conflicts::build_plan(&files, &config).unwrap();
        let conflicting: Vec<PathBuf> = conflicts::conflicts(&plan)
            .iter()
            .map(|e| e.photo.path.clone())
            .collect();
        assert_eq!(conflicting.len(), 4);
        *w.pending.borrow_mut() = Some((plan, config));
        w.transition(WindowState::ConflictReview);
        w.start_compare(conflicting);
        let dialog = w.compare.borrow().as_ref().unwrap().dialog.clone();
        // Overwrite a.jpg only: Skip until it comes up, then skip the rest.
        let current = || {
            w.compare
                .borrow()
                .as_ref()
                .and_then(|c| c.queue.current().map(|(p, _)| p.to_path_buf()))
        };
        while current().is_some_and(|p| !p.ends_with("a.jpg")) {
            dialog.decision.emit(&CompareDecision::Skip);
        }
        dialog.decision.emit(&CompareDecision::Overwrite);
        if current().is_some() {
            dialog.decision.emit(&CompareDecision::SkipAllRemaining);
        }
        pump_until("decide-each import", Duration::from_secs(20), || {
            w.state.get() == WindowState::Complete
        });
        assert_ne!(
            std::fs::read(dst.join("a.jpg")).unwrap(),
            b"old a",
            "a.jpg overwritten"
        );
        assert_eq!(
            std::fs::read(dst.join("b.JPG")).unwrap(),
            b"old b",
            "b.JPG skipped"
        );
        assert!(!dst.join("a_1.jpg").exists());

        // Settings were written under the throwaway HOME, not the real one.
        let saved = settings::load_from(&home.path().join(".config/photo-importer/settings.json"));
        assert_eq!(saved.destination, dst.display().to_string());
        w.shutdown();
    }
}
