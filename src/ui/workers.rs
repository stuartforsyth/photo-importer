//! Background work and the messages it posts back to the GTK main loop.
//! Workers never touch widgets; everything goes through one channel.

use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::{Arc, Condvar, Mutex};

use image::RgbImage;

use crate::core::importer::ProgressEvent;
use crate::models::{ImportConfig, ImportResult, PhotoMetadata};

/// Results from worker threads. Scan-derived messages carry the scan
/// generation so results from a superseded scan are dropped.
pub enum Msg {
    ScanFound {
        generation: u64,
        count: usize,
    },
    ScanDone {
        generation: u64,
        paths: Vec<PathBuf>,
    },
    Metadata {
        generation: u64,
        index: usize,
        metadata: PhotoMetadata,
    },
    Preview {
        generation: u64,
        index: usize,
        image: RgbImage,
    },
    Thumbnail {
        generation: u64,
        index: usize,
        image: Option<RgbImage>,
    },
    ImportProgress(ProgressEvent),
    ImportDone {
        result: ImportResult,
        config: ImportConfig,
    },
    EjectDone(Result<(), String>),
}

pub type Sender = async_channel::Sender<Msg>;

type Job = Box<dyn FnOnce() + Send>;

struct Queue {
    jobs: Mutex<VecDeque<Job>>,
    ready: Condvar,
}

/// Fixed-size FIFO worker pool. `clear` drops queued jobs; running ones finish
/// and their (stale-generation) results are ignored by the receiver.
pub struct Pool {
    queue: Arc<Queue>,
}

impl Pool {
    pub fn new(name: &str, workers: usize) -> Self {
        let queue = Arc::new(Queue {
            jobs: Mutex::default(),
            ready: Condvar::new(),
        });
        for i in 0..workers {
            let queue = queue.clone();
            std::thread::Builder::new()
                .name(format!("{name}-{i}"))
                .spawn(move || {
                    loop {
                        let job = {
                            let mut jobs = queue.jobs.lock().unwrap();
                            loop {
                                match jobs.pop_front() {
                                    Some(job) => break job,
                                    None => jobs = queue.ready.wait(jobs).unwrap(),
                                }
                            }
                        };
                        job();
                    }
                })
                .expect("spawn worker thread");
        }
        Self { queue }
    }

    #[cfg_attr(not(test), allow(dead_code))]
    pub fn submit(&self, job: impl FnOnce() + Send + 'static) {
        self.queue.jobs.lock().unwrap().push_back(Box::new(job));
        self.queue.ready.notify_one();
    }

    pub fn submit_all(&self, jobs: impl IntoIterator<Item = Job>) {
        self.queue.jobs.lock().unwrap().extend(jobs);
        self.queue.ready.notify_all();
    }

    pub fn clear(&self) {
        self.queue.jobs.lock().unwrap().clear();
    }
}

/// Worker counts: reads mostly wait on the drive, so more threads than cores
/// helps, capped so a slow drive is not thrashed.
pub fn thumbnail_workers() -> usize {
    std::thread::available_parallelism()
        .map_or(4, |n| n.get())
        .min(8)
}
pub const PREVIEW_WORKERS: usize = 4;
pub const METADATA_WORKERS: usize = 8;

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;
    use std::time::Duration;

    #[test]
    fn pool_runs_jobs_and_clear_drops_queued_ones() {
        let pool = Pool::new("test", 1);
        let (tx, rx) = mpsc::channel();
        let (gate_tx, gate_rx) = mpsc::channel::<()>();
        // First job blocks the only worker so the rest stay queued.
        let t = tx.clone();
        pool.submit(move || {
            gate_rx.recv().unwrap();
            t.send(0).unwrap();
        });
        for i in 1..=3 {
            let t = tx.clone();
            pool.submit(move || t.send(i).unwrap());
        }
        std::thread::sleep(Duration::from_millis(50));
        pool.clear();
        let t = tx.clone();
        pool.submit(move || t.send(9).unwrap());
        gate_tx.send(()).unwrap();
        let got: Vec<i32> = (0..2)
            .map(|_| rx.recv_timeout(Duration::from_secs(2)).unwrap())
            .collect();
        assert_eq!(got, [0, 9]);
        assert!(rx.recv_timeout(Duration::from_millis(100)).is_err());
    }
}
