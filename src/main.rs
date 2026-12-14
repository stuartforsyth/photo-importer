fn main() -> gtk::glib::ExitCode {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("warn")).init();
    // Optional source folder to scan on launch.
    let source = std::env::args_os().nth(1).map(std::path::PathBuf::from);
    photo_importer::ui::app::run(source)
}
