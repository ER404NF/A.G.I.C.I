//! The runtime pieces of the backfill handler (ADR-0097, slice 2.7a): each is a port of a Python twin and is held to
//! it by a differential test.
#![forbid(unsafe_code)]

pub mod budget;
pub mod disk;
pub mod raw;
pub mod retry;
