"""
Zero-copy(-ish) frame hand-off between the grab process and the detection
process, replacing a multiprocessing.Queue for that specific hop.

A Queue pickles the whole captured frame on every hop - even at a modest
ROI size that's a non-trivial amount of CPU spent serializing/copying a
numpy array on every single frame, competing with capture and YOLO
inference for the same cores. This buffer instead writes frames directly
into shared memory; the consumer only gets a small "there's a new frame"
signal and then does a single fast numpy copy out of shared memory - no
pickling involved.

Double-buffered, single producer / single consumer:
- write() always writes into whichever of the two buffers is NOT the
  current "latest" one, then flips the latest-index only after the write
  completes, so `latest` always points at a complete frame.
- read() copies out of the latest buffer immediately, which is safe as
  long as that copy finishes well within one capture period - true here
  since a screen grab takes milliseconds and copying a small ROI frame
  takes microseconds.
"""

from dataclasses import dataclass
from multiprocessing import Event, Value
from multiprocessing import shared_memory
from typing import Any, List, Optional, Tuple

import numpy as np


@dataclass
class SharedFrameHandle:
    """Picklable descriptor passed into each process's Process(args=...).

    Attach to it with SharedFrameBuffer(handle) inside whichever process
    needs to read or write frames.
    """
    names: Tuple[str, str]
    shape: Tuple[int, int, int]
    dtype: str
    latest: Any        # multiprocessing.Value('i', ...)
    new_frame: Any      # multiprocessing.Event


def create_shared_frame_handle(
    shape: Tuple[int, int, int],
    dtype=np.uint8,
) -> Tuple[SharedFrameHandle, List[shared_memory.SharedMemory]]:
    """
    Create the underlying shared memory segments and sync primitives.

    Call once, in the parent process, before spawning the grab/detection
    processes. Returns the handle to pass into each process, plus the
    list of owned SharedMemory objects - keep those alive in the parent
    and pass them to unlink_shared_frame_handle() on shutdown.
    """
    np_dtype = np.dtype(dtype)
    nbytes = int(np.prod(shape)) * np_dtype.itemsize

    shms = [
        shared_memory.SharedMemory(create=True, size=nbytes)
        for _ in range(2)
    ]

    handle = SharedFrameHandle(
        names=(shms[0].name, shms[1].name),
        shape=shape,
        dtype=np_dtype.name,
        latest=Value('i', -1),
        new_frame=Event(),
    )
    return handle, shms


def unlink_shared_frame_handle(shms: List[shared_memory.SharedMemory]) -> None:
    """Release the shared memory segments created by create_shared_frame_handle()."""
    for shm in shms:
        try:
            shm.close()
            shm.unlink()
        except FileNotFoundError:
            pass


class SharedFrameBuffer:
    """Read/write access to the frame buffer described by a SharedFrameHandle."""

    def __init__(self, handle: SharedFrameHandle):
        self._handle = handle
        self._dtype = np.dtype(handle.dtype)
        self._shms = [
            shared_memory.SharedMemory(name=name, create=False)
            for name in handle.names
        ]
        self._arrays = [
            np.ndarray(handle.shape, dtype=self._dtype, buffer=shm.buf)
            for shm in self._shms
        ]

    def write(self, frame: np.ndarray) -> None:
        """Producer side: publish a new frame. Only ever call this from
        one process."""
        current = self._handle.latest.value
        target = 0 if current != 0 else 1

        self._arrays[target][...] = frame

        with self._handle.latest.get_lock():
            self._handle.latest.value = target
        self._handle.new_frame.set()

    def read(self, timeout: float = 0.01) -> Optional[np.ndarray]:
        """Consumer side: block up to `timeout` seconds for a new frame,
        returning a private copy (safe to hold onto/mutate), or None if
        no new frame arrived in time."""
        if not self._handle.new_frame.wait(timeout):
            return None
        self._handle.new_frame.clear()

        idx = self._handle.latest.value
        if idx < 0:
            return None
        return self._arrays[idx].copy()

    def close(self) -> None:
        for shm in self._shms:
            shm.close()
