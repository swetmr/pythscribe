//! ONE fallible allocation interface (requirements 4.2.5): the crate has no `alloc` crate, so `Vec`, `Box`, `String`
//! do not exist here. Every growing structure is an [`SreVec`] over one [`SreAlloc`], and every growing method returns
//! `Result<_, MemoryError>` -- allocation failure is the engine's `memory-error` status, never an abort.
//!
//! The binding differs per linkage: the native build (`cargo test`, `sre_diff`) uses [`native::SystemAlloc`] over
//! `std::alloc`; the wasm32 blob (R2) binds the `sre_host` imports of `imports.txt`.
use core::marker::PhantomData;
use core::mem::{align_of, size_of};
use core::ptr::{self, NonNull};

/// The bound of the stack check: `tail <= STACK_GUARD <= margin` (`crates/pyths_sre/blob/reserve.json`, the recipe's
/// `stack_margin`; both asserted by `test_sre_blob.py`). At least `tail`, the most one recursion level can need with
/// everything it calls below it, so a level that passes the check cannot leave the stack region; at most the margin,
/// because `STACK_TOP = reserve + margin` leaves exactly that much at the deepest legal level, and a larger guard refuses
/// the depth the contract admits. `STACK_LO` is 0 in both linkages (both link the stack first, requirements 4.7.7 L4).
pub const STACK_GUARD: usize = 4096;

/// Requirements 4.2.5, defence in depth: is there room for one more recursion level? The depth counter and the sized
/// stack make `false` unreachable; a wrapped `i32.sub` would land inside the stack region without trapping, so the wrap
/// is not relied on. Native builds run on the harness's own thread stack.
#[inline(always)]
pub fn stack_ok() -> bool {
    #[cfg(target_arch = "wasm32")]
    {
        let probe = 0u8;
        core::hint::black_box(&probe) as *const u8 as usize >= STACK_GUARD
    }
    #[cfg(not(target_arch = "wasm32"))]
    {
        true
    }
}

/// The engine ran out of memory (CPython: `MemoryError`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MemoryError;

/// The allocator contract. `try_alloc` returns `None` instead of aborting.
///
/// # Safety
/// An implementor must return memory of at least `size` bytes aligned to `align`, valid until `free`d (or, for
/// `try_grow`, until the next `try_grow`/`free` of the returned pointer); `try_grow` preserves the first `old` bytes.
pub unsafe trait SreAlloc {
    fn try_alloc(&self, size: usize, align: usize) -> Option<NonNull<u8>>;
    /// # Safety
    /// `p` was returned by this allocator for `(old, align)` and is not used after a successful grow.
    unsafe fn try_grow(
        &self,
        p: NonNull<u8>,
        old: usize,
        new: usize,
        align: usize,
    ) -> Option<NonNull<u8>>;
    /// # Safety
    /// `p` was returned by this allocator for `(size, align)` and is not used afterwards.
    unsafe fn free(&self, p: NonNull<u8>, size: usize, align: usize);
}

/// The allocator handle every structure carries. Native (`cargo test`, `sre_diff`): any [`SreAlloc`]. In the blob ONE
/// concrete type, so nothing dispatches through a vtable: `call_indirect` and a table are refused by the #534 splice
/// (S4) and by the feature scan.
#[cfg(feature = "native")]
pub type Alloc<'a> = &'a dyn SreAlloc;
#[cfg(not(feature = "native"))]
pub type Alloc<'a> = &'a HostAlloc;

/// The wasm32 binding: the `sre_host` imports of `imports.txt`, resolved at link time (requirements 4.4, 4.7.2 item 3):
/// the kernel's stateless `__alloc` binding, or the standalone module's bump allocator over the arena `__sreCall`
/// resets. `sre_arena_begin(end_of_inrec)` is the engine's first action in every call (requirements 4.3): the bump
/// pointer goes just after the `InRec`. A returned `0` is an allocation failure.
#[cfg(not(feature = "native"))]
pub struct HostAlloc;

#[cfg(not(feature = "native"))]
mod host {
    #[link(wasm_import_module = "sre_host")]
    extern "C" {
        pub fn sre_arena_begin(p: u32);
        pub fn sre_alloc(size: u32, align: u32) -> u32;
        pub fn sre_grow(p: u32, old: u32, new: u32, align: u32) -> u32;
        pub fn sre_free(p: u32, size: u32, align: u32);
    }
}

#[cfg(not(feature = "native"))]
pub use host::sre_arena_begin;

// SAFETY: the host's allocator keeps the `SreAlloc` contract; a failure is `0`, which `NonNull::new` turns into `None`.
#[cfg(not(feature = "native"))]
unsafe impl SreAlloc for HostAlloc {
    fn try_alloc(&self, size: usize, align: usize) -> Option<NonNull<u8>> {
        // SAFETY: a pure call of the host allocator.
        NonNull::new(unsafe { host::sre_alloc(size as u32, align as u32) } as usize as *mut u8)
    }
    unsafe fn try_grow(
        &self,
        p: NonNull<u8>,
        old: usize,
        new: usize,
        align: usize,
    ) -> Option<NonNull<u8>> {
        // SAFETY: the caller's contract.
        NonNull::new(unsafe {
            host::sre_grow(
                p.as_ptr() as usize as u32,
                old as u32,
                new as u32,
                align as u32,
            )
        } as usize as *mut u8)
    }
    unsafe fn free(&self, p: NonNull<u8>, size: usize, align: usize) {
        // SAFETY: the caller's contract.
        unsafe { host::sre_free(p.as_ptr() as usize as u32, size as u32, align as u32) }
    }
}

/// A growable array over an [`SreAlloc`]; the only growing structure of the engine.
pub struct SreVec<'a, T> {
    ptr: NonNull<T>,
    len: usize,
    cap: usize,
    alloc: Alloc<'a>,
    _own: PhantomData<T>,
}

impl<'a, T> SreVec<'a, T> {
    pub fn new(alloc: Alloc<'a>) -> Self {
        SreVec {
            ptr: NonNull::dangling(),
            len: 0,
            cap: 0,
            alloc,
            _own: PhantomData,
        }
    }

    pub fn with_capacity(alloc: Alloc<'a>, n: usize) -> Result<Self, MemoryError> {
        let mut v = Self::new(alloc);
        v.reserve(n)?;
        Ok(v)
    }

    #[inline]
    pub fn alloc(&self) -> Alloc<'a> {
        self.alloc
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.len
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    #[inline]
    pub fn as_slice(&self) -> &[T] {
        // SAFETY: `len` elements are initialised at `ptr` (or len == 0 and the slice is empty).
        unsafe { core::slice::from_raw_parts(self.ptr.as_ptr(), self.len) }
    }

    #[inline]
    pub fn as_mut_slice(&mut self) -> &mut [T] {
        // SAFETY: as `as_slice`, with unique access.
        unsafe { core::slice::from_raw_parts_mut(self.ptr.as_ptr(), self.len) }
    }

    /// Ensure room for `additional` more elements.
    pub fn reserve(&mut self, additional: usize) -> Result<(), MemoryError> {
        let need = self.len.checked_add(additional).ok_or(MemoryError)?;
        if need <= self.cap {
            return Ok(());
        }
        let mut new_cap = if self.cap == 0 { 4 } else { self.cap };
        while new_cap < need {
            new_cap = new_cap.checked_mul(2).ok_or(MemoryError)?;
        }
        self.grow_to(new_cap)
    }

    fn grow_to(&mut self, new_cap: usize) -> Result<(), MemoryError> {
        let elem = size_of::<T>();
        if elem == 0 {
            self.cap = usize::MAX;
            return Ok(());
        }
        let new_bytes = new_cap.checked_mul(elem).ok_or(MemoryError)?;
        if new_bytes > isize::MAX as usize {
            return Err(MemoryError);
        }
        let align = align_of::<T>();
        let p = if self.cap == 0 {
            self.alloc.try_alloc(new_bytes, align)
        } else {
            // SAFETY: `ptr` came from this allocator with (cap*elem, align).
            unsafe {
                self.alloc
                    .try_grow(self.ptr.cast(), self.cap * elem, new_bytes, align)
            }
        }
        .ok_or(MemoryError)?;
        self.ptr = p.cast();
        self.cap = new_cap;
        Ok(())
    }

    pub fn push(&mut self, v: T) -> Result<(), MemoryError> {
        if self.len == self.cap {
            self.reserve(1)?;
        }
        // SAFETY: len < cap, so the slot is allocated and uninitialised.
        unsafe { ptr::write(self.ptr.as_ptr().add(self.len), v) };
        self.len += 1;
        Ok(())
    }

    pub fn pop(&mut self) -> Option<T> {
        if self.len == 0 {
            return None;
        }
        self.len -= 1;
        // SAFETY: the slot at `len` was initialised and is now out of the live range.
        Some(unsafe { ptr::read(self.ptr.as_ptr().add(self.len)) })
    }

    pub fn insert(&mut self, i: usize, v: T) -> Result<(), MemoryError> {
        assert!(i <= self.len, "SreVec::insert out of range");
        if self.len == self.cap {
            self.reserve(1)?;
        }
        // SAFETY: shifts the initialised tail right by one into allocated space, then writes the slot.
        unsafe {
            let p = self.ptr.as_ptr().add(i);
            ptr::copy(p, p.add(1), self.len - i);
            ptr::write(p, v);
        }
        self.len += 1;
        Ok(())
    }

    pub fn remove(&mut self, i: usize) -> T {
        assert!(i < self.len, "SreVec::remove out of range");
        // SAFETY: reads the element, then shifts the initialised tail left by one.
        unsafe {
            let p = self.ptr.as_ptr().add(i);
            let v = ptr::read(p);
            ptr::copy(p.add(1), p, self.len - i - 1);
            self.len -= 1;
            v
        }
    }

    /// Replace the element at `i` by the elements of `items` (CPython's `seq[i:i+1] = items`).
    pub fn splice_one(&mut self, i: usize, mut items: SreVec<'a, T>) -> Result<(), MemoryError> {
        assert!(i < self.len, "SreVec::splice_one out of range");
        let n = items.len();
        // The replaced element is dropped; `items` moves in (its buffer is then freed empty).
        drop(self.remove(i));
        self.reserve(n)?;
        // SAFETY: room for `n` more elements was reserved; the tail is shifted right by `n`, the items are moved in
        // bitwise and `items` forgets them.
        unsafe {
            let p = self.ptr.as_ptr().add(i);
            ptr::copy(p, p.add(n), self.len - i);
            ptr::copy_nonoverlapping(items.ptr.as_ptr(), p, n);
            items.len = 0;
        }
        self.len += n;
        Ok(())
    }

    pub fn truncate(&mut self, n: usize) {
        while self.len > n {
            drop(self.pop());
        }
    }

    pub fn clear(&mut self) {
        self.truncate(0);
    }

    #[inline]
    pub fn last(&self) -> Option<&T> {
        self.as_slice().last()
    }

    #[inline]
    pub fn get(&self, i: usize) -> Option<&T> {
        self.as_slice().get(i)
    }
}

impl<'a, T: Copy> SreVec<'a, T> {
    /// Shrink to `n` (`T` has no drop glue); the matcher's stack pops through this.
    #[inline(always)]
    pub fn set_len_down(&mut self, n: usize) {
        debug_assert!(n <= self.len);
        self.len = n.min(self.len);
    }

    pub fn extend_from_slice(&mut self, xs: &[T]) -> Result<(), MemoryError> {
        self.reserve(xs.len())?;
        for &x in xs {
            // SAFETY: capacity was reserved for every element.
            unsafe { ptr::write(self.ptr.as_ptr().add(self.len), x) };
            self.len += 1;
        }
        Ok(())
    }

    /// `n` copies of `x`.
    pub fn filled(alloc: Alloc<'a>, x: T, n: usize) -> Result<Self, MemoryError> {
        let mut v = Self::with_capacity(alloc, n)?;
        for _ in 0..n {
            v.push(x)?;
        }
        Ok(v)
    }
}

impl<'a, T> Drop for SreVec<'a, T> {
    fn drop(&mut self) {
        self.clear();
        if self.cap != 0 && size_of::<T>() != 0 {
            // SAFETY: `ptr` came from this allocator with exactly (cap*elem, align).
            unsafe {
                self.alloc
                    .free(self.ptr.cast(), self.cap * size_of::<T>(), align_of::<T>())
            };
        }
    }
}

impl<'a, T> core::ops::Deref for SreVec<'a, T> {
    type Target = [T];
    fn deref(&self) -> &[T] {
        self.as_slice()
    }
}

impl<'a, T> core::ops::DerefMut for SreVec<'a, T> {
    fn deref_mut(&mut self) -> &mut [T] {
        self.as_mut_slice()
    }
}

impl<'a, T: PartialEq> PartialEq for SreVec<'a, T> {
    fn eq(&self, other: &Self) -> bool {
        self.as_slice() == other.as_slice()
    }
}

impl<'a, T: core::fmt::Debug> core::fmt::Debug for SreVec<'a, T> {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.debug_list().entries(self.as_slice()).finish()
    }
}

/// The native binding (the `native` feature only): `std::alloc`.
#[cfg(feature = "native")]
pub mod native {
    use super::SreAlloc;
    use core::ptr::NonNull;
    use std::alloc::{alloc, dealloc, realloc, Layout};

    pub struct SystemAlloc;

    // SAFETY: delegates to std's global allocator with exact layouts.
    unsafe impl SreAlloc for SystemAlloc {
        fn try_alloc(&self, size: usize, align: usize) -> Option<NonNull<u8>> {
            let layout = Layout::from_size_align(size.max(1), align).ok()?;
            // SAFETY: a non-zero-size layout.
            NonNull::new(unsafe { alloc(layout) })
        }
        unsafe fn try_grow(
            &self,
            p: NonNull<u8>,
            old: usize,
            new: usize,
            align: usize,
        ) -> Option<NonNull<u8>> {
            let layout = Layout::from_size_align(old.max(1), align).ok()?;
            // SAFETY: the caller's contract; `new` is non-zero (callers grow).
            NonNull::new(unsafe { realloc(p.as_ptr(), layout, new.max(1)) })
        }
        unsafe fn free(&self, p: NonNull<u8>, size: usize, align: usize) {
            if let Ok(layout) = Layout::from_size_align(size.max(1), align) {
                // SAFETY: the caller's contract.
                unsafe { dealloc(p.as_ptr(), layout) }
            }
        }
    }

    /// The harness's arena: a bump allocator over a caller-owned buffer, the native twin of the standalone module's
    /// allocator (requirements 4.7.2 item 3), so `abi::call` runs natively on the same offsets as in the blob.
    pub struct ArenaAlloc {
        pub base: *mut u8,
        pub cap: usize,
        pub bump: core::cell::Cell<usize>,
    }

    // SAFETY: every returned range lies inside `[base, base + cap)`, is aligned and is handed out once.
    unsafe impl SreAlloc for ArenaAlloc {
        fn try_alloc(&self, size: usize, align: usize) -> Option<NonNull<u8>> {
            let at = self.bump.get().checked_add(align - 1)? & !(align - 1);
            let end = at.checked_add(size)?;
            if end > self.cap {
                return None;
            }
            self.bump.set(end);
            // SAFETY: `at < cap`, inside the caller's buffer.
            NonNull::new(unsafe { self.base.add(at) })
        }
        unsafe fn try_grow(
            &self,
            p: NonNull<u8>,
            old: usize,
            new: usize,
            align: usize,
        ) -> Option<NonNull<u8>> {
            let off = p.as_ptr() as usize - self.base as usize;
            if off + old == self.bump.get() && off + new <= self.cap {
                self.bump.set(off + new);
                return Some(p);
            }
            let q = self.try_alloc(new, align)?;
            // SAFETY: both ranges are inside the buffer; the new one lies after the old one's end.
            unsafe { core::ptr::copy_nonoverlapping(p.as_ptr(), q.as_ptr(), old) };
            Some(q)
        }
        unsafe fn free(&self, _p: NonNull<u8>, _size: usize, _align: usize) {}
    }

    /// A test allocator that fails after `budget` bytes (the `memory-error` path).
    pub struct Budget {
        pub budget: core::cell::Cell<usize>,
    }

    // SAFETY: as SystemAlloc, with a byte budget in front.
    unsafe impl SreAlloc for Budget {
        fn try_alloc(&self, size: usize, align: usize) -> Option<NonNull<u8>> {
            if size > self.budget.get() {
                return None;
            }
            self.budget.set(self.budget.get() - size);
            SystemAlloc.try_alloc(size, align)
        }
        unsafe fn try_grow(
            &self,
            p: NonNull<u8>,
            old: usize,
            new: usize,
            align: usize,
        ) -> Option<NonNull<u8>> {
            if new.saturating_sub(old) > self.budget.get() {
                return None;
            }
            self.budget.set(self.budget.get() - new.saturating_sub(old));
            // SAFETY: the caller's contract.
            unsafe { SystemAlloc.try_grow(p, old, new, align) }
        }
        unsafe fn free(&self, p: NonNull<u8>, size: usize, align: usize) {
            // SAFETY: the caller's contract.
            unsafe { SystemAlloc.free(p, size, align) }
        }
    }
}
