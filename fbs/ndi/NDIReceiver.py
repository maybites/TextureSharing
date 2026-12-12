from typing import Any
from cyndilib.receiver import Receiver
from cyndilib.wrapper.ndi_recv import RecvColorFormat, RecvBandwidth
from cyndilib.video_frame import VideoFrameSync

import bpy
import logging
import numpy as np

from ..FrameBufferSharingClient import FrameBufferSharingClient
from ..fast_upload import ImageUploader, FrameClock, POLL_INTERVAL

import time

# after this long without a connection, say so once in the console
CONNECT_TIMEOUT = 5.0


def _unpadded(vf, width, height):
	# NDI pads each row to its line stride; drop the extra bytes (a view, no copy).
	# Without this, widths that aren't a multiple of 8 failed to reshape.
	# (Suggested and tested by maybites in the review of #70.)
	stride = vf.get_line_stride()
	rows = vf.get_array()[: height * stride].reshape(height, stride)
	return rows[:, : width * 4]

class NDIReceiver(FrameBufferSharingClient):
	def __init__(self, name: str = "NDIReceiver"):
		super().__init__(name)
		self.receiver = None
		self.source = None
		self.video_frame = None
		self.uploader = ImageUploader()
		self.clock = FrameClock()
		self._connect_deadline = None

	# live numbers (not shown in the panel yet; handy for testing and a future readout)
	@property
	def fps(self):
		return self.uploader.fps

	@property
	def path(self):
		return self.uploader.path

	def setup(self, servers):
		for source in servers:
			if source.name == self.name:
				# Create receiver with RGBX format and highest bandwidth
				self.receiver = Receiver(
					color_format=RecvColorFormat.RGBX_RGBA,
					bandwidth=RecvBandwidth.highest
				)
				
				# Create and set up video frame sync
				vf = VideoFrameSync()
				self.receiver.frame_sync.set_video_frame(vf)
				
				# Set source and connect
				self.receiver.set_source(source)
				self.source = source
				
				# Don't wait for the connection here: that held up Blender's UI. The
				# timer checks it instead and starts uploading once it is there.
				self._connect_deadline = time.perf_counter() + CONNECT_TIMEOUT

	def has_new_frame(self) -> bool:
		if not self.receiver:
			return False
		
		# Use frame_sync to capture video
		self.receiver.frame_sync.capture_video()
		vf = self.receiver.frame_sync.video_frame
		if vf is not None and vf.get_data_size() > 0:
			self.video_frame = vf
			return True
		return False

	def new_frame_image(self) -> bool:
		return self.has_new_frame()
		
	def apply_frame_to_image(self, target_image: bpy.types.Image):
		if not self.video_frame:
			return
		width, height = self.video_frame.get_resolution()
		self.uploader.upload(target_image, _unpadded(self.video_frame, width, height), width, height)

	def timer_call(self, item):
		if item.enable != 1:
			return None
		image = item.texs_image
		self.uploader.tick(image)
		if not self.receiver:
			return POLL_INTERVAL
		if self._connect_deadline is not None:
			if not self.receiver.is_connected():
				if time.perf_counter() > self._connect_deadline:
					logging.warning(f"NDI source '{self.name}' has not connected after {CONNECT_TIMEOUT:.0f} s; frames will show up once it does")
					self._connect_deadline = None
				return POLL_INTERVAL
			self._connect_deadline = None

		# frame sync always hands back a frame, repeating the last one until a
		# new one arrives, so use its timestamp to upload each frame only once
		self.receiver.frame_sync.capture_video()
		vf = self.receiver.frame_sync.video_frame
		if vf is None or vf.get_data_size() <= 0:
			return POLL_INTERVAL
		if not self.clock.is_new(vf.get_timestamp_posix()):
			return POLL_INTERVAL

		width, height = vf.get_resolution()
		self.uploader.upload(image, _unpadded(vf, width, height), width, height, flip=item.is_flipped)
		return POLL_INTERVAL

	def can_memory_buffer(self) -> bool:
		return False

	def create_memory_buffer(self, texture_name: str, size: int):
		logging.warning("NDI does not support memory buffer. Could not create memory buffer.")

	def read_memory_buffer(self, texture_name: str, buffer):
		logging.warning("NDI does not support memory buffer. Could not read memory buffer.")

	def release(self):
		# cyndilib's Receiver has no context-manager exit; disconnect() closes it
		if self.receiver:
			self.receiver.disconnect()
			self.receiver = None
