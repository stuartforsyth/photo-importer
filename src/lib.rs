//! Photo Importer: Rust port of the Python `photo_importer` package.
//!
//! `core` holds the GTK-free logic (scan, metadata, rename, plan, import,
//! eject); `models` and `settings` are the shared data types.

pub mod core;
pub mod models;
pub mod settings;
pub mod ui;
