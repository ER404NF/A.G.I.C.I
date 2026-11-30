//! A stop request that can be checked, awaited and cloned (the Python worker's `asyncio.Event`).

use tokio::sync::watch;

#[derive(Debug)]
pub struct StopHandle(watch::Sender<bool>);

#[derive(Clone, Debug)]
pub struct StopSignal(watch::Receiver<bool>);

#[must_use]
pub fn stop_pair() -> (StopHandle, StopSignal) {
    let (sender, receiver) = watch::channel(false);
    (StopHandle(sender), StopSignal(receiver))
}

impl StopHandle {
    pub fn trigger(&self) {
        let _ = self.0.send(true);
    }
}

impl StopSignal {
    #[must_use]
    pub fn is_set(&self) -> bool {
        *self.0.borrow()
    }

    /// Returns when a stop has been requested. If every handle is dropped without one, it waits for ever:
    /// nobody can stop the worker any more, which is not the same as being told to.
    pub async fn wait(&mut self) {
        loop {
            if *self.0.borrow_and_update() {
                return;
            }
            if self.0.changed().await.is_err() {
                std::future::pending::<()>().await;
            }
        }
    }
}
