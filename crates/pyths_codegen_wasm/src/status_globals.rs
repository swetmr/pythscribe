//! Global layout prefix, shared with the structural raise scanner.

/// The heap pointer's index in every layout that has a heap: the prefix starts here,
/// heap first. In a layout without a heap this index is the error code, so a write
/// of it is emitted only by code that exists with the heap.
pub(crate) const HEAP_GLOBAL: u32 = 0;

#[derive(Clone, Copy)]
pub(crate) enum StatusGlobal {
    Heap,
    ErrorCode,
    ErrorMessage,
}

/// The module imports only functions. Pointer boundaries, including strings
/// and lists, and engine modules all request the heap prefix.
pub(crate) fn status_globals(
    needs_heap: bool,
    needs_errors: bool,
) -> impl Iterator<Item = (u32, StatusGlobal)> {
    (HEAP_GLOBAL..).zip(
        [
            needs_heap.then_some(StatusGlobal::Heap),
            needs_errors.then_some(StatusGlobal::ErrorCode),
            (needs_errors && needs_heap).then_some(StatusGlobal::ErrorMessage),
        ]
        .into_iter()
        .flatten(),
    )
}
