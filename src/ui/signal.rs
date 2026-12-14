//! A minimal Rust-side signal: widgets expose `connect_*` without GObject
//! subclassing. Handlers are cloned out before running, so a handler may
//! safely call back into the widget that emitted.

use std::cell::RefCell;
use std::rc::Rc;

type Handlers<T> = Vec<Rc<dyn Fn(&T)>>;

pub struct Signal<T>(Rc<RefCell<Handlers<T>>>);

impl<T> Default for Signal<T> {
    fn default() -> Self {
        Self(Rc::default())
    }
}

impl<T> Clone for Signal<T> {
    fn clone(&self) -> Self {
        Self(self.0.clone())
    }
}

impl<T> Signal<T> {
    pub fn connect(&self, handler: impl Fn(&T) + 'static) {
        self.0.borrow_mut().push(Rc::new(handler));
    }

    pub fn emit(&self, value: &T) {
        let handlers = self.0.borrow().clone();
        for handler in handlers {
            handler(value);
        }
    }
}
