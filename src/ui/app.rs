//! Application entry: CSS, settings, and the single main window.

use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;

use adw::prelude::*;
use gtk::{gdk, glib, graphene};

use crate::settings;
use crate::ui::window::MainWindow;

pub const APP_ID: &str = "io.github.photo_importer";

/// Run the app. `source`, if given, is scanned straight away.
pub fn run(source: Option<PathBuf>) -> glib::ExitCode {
    let app = adw::Application::builder().application_id(APP_ID).build();
    let window: Rc<RefCell<Option<Rc<MainWindow>>>> = Rc::default();
    let w = window.clone();
    app.connect_activate(move |app| {
        let existing = w.borrow().clone();
        let main = existing.unwrap_or_else(|| {
            load_css();
            let main = MainWindow::new(app, settings::load());
            *w.borrow_mut() = Some(main.clone());
            if let Some(source) = &source {
                main.open_source(source.clone());
            }
            schedule_debug_snapshot(&main.window);
            main
        });
        main.window.present();
    });
    app.connect_shutdown(move |_| {
        if let Some(main) = window.borrow_mut().take() {
            main.shutdown();
        }
    });
    // Arguments are handled above, not by GApplication.
    app.run_with_args(&[std::env::args().next().unwrap_or_default()])
}

fn load_css() {
    let Some(display) = gdk::Display::default() else {
        log::warn!("css: no default display, skipping stylesheet");
        return;
    };
    let provider = gtk::CssProvider::new();
    provider.load_from_string(include_str!("style.css"));
    gtk::style_context_add_provider_for_display(
        &display,
        &provider,
        gtk::STYLE_PROVIDER_PRIORITY_APPLICATION,
    );
}

/// Development aid: `PHOTO_IMPORTER_SNAPSHOT=/tmp/shot.png[:SECONDS]` saves a
/// PNG of the window after SECONDS (default 5).
fn schedule_debug_snapshot(window: &adw::ApplicationWindow) {
    let Ok(spec) = std::env::var("PHOTO_IMPORTER_SNAPSHOT") else {
        return;
    };
    let (path, secs) = match spec.rsplit_once(':') {
        Some((p, s)) if s.parse::<u32>().is_ok() => (p.to_string(), s.parse().unwrap()),
        _ => (spec, 5),
    };
    let window = window.clone();
    glib::timeout_add_seconds_local_once(secs, move || {
        let (w, h) = (window.width() as f32, window.height() as f32);
        let paintable = gtk::WidgetPaintable::new(Some(&window));
        let snapshot = gtk::Snapshot::new();
        paintable.snapshot(&snapshot, w as f64, h as f64);
        let (Some(node), Some(renderer)) = (
            snapshot.to_node(),
            window.native().and_then(|n| n.renderer()),
        ) else {
            log::warn!("snapshot: nothing to render");
            return;
        };
        let texture = renderer.render_texture(&node, Some(&graphene::Rect::new(0.0, 0.0, w, h)));
        match texture.save_to_png(&path) {
            Ok(()) => eprintln!("snapshot saved to {path}"),
            Err(e) => log::warn!("snapshot: {e}"),
        }
    });
}
