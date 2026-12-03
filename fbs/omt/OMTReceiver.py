import cyomtlib as omt

import bpy
import logging
import numpy as np

from ..FrameBufferSharingClient import FrameBufferSharingClient
from ..fast_upload import ImageUploader, POLL_INTERVAL

class OMTReceiver(FrameBufferSharingClient):
	def __init__(self, name: str = "OMTReceiver"):
		super().__init__(name)
		self.receiver = None
		self.video_frame = None
		self.uploader = ImageUploader()

	# live numbers (not shown in the panel yet; handy for testing and a future readout)
	@property
	def fps(self):
		return self.uploader.fps

	@property
	def path(self):
		return self.uploader.path

	def setup(self, servers):
		for source in servers:
			if source == self.name:
				self.receiver = omt.Receiver(source, video_format=omt.PreferredVideoFormat.BGRA)
				self.receiver.__enter__()

	def has_new_frame(self) -> bool:
		if not self.receiver:
			return False

		frame = self.receiver.receive(omt.FrameType.VIDEO, timeout_ms=0)
		if isinstance(frame, omt.VideoFrame):
			self.video_frame = frame
			return True
		return False

	def new_frame_image(self) -> bool:
		return self.has_new_frame()

	def apply_frame_to_image(self, target_image: bpy.types.Image):
		if not self.video_frame:
			return
		# packed() returns a (height, width, 4) uint8 BGRA view
		pixels = self.video_frame.packed()
		height, width = pixels.shape[0], pixels.shape[1]
		self.uploader.upload(target_image, pixels, width, height, bgra=True)

	def timer_call(self, item):
		if item.enable != 1:
			return None
		image = item.texs_image
		self.uploader.tick(image)
		if not self.receiver:
			return POLL_INTERVAL

		# take the newest waiting frame; older ones would only be overwritten
		frame = None
		for _ in range(8):
			received = self.receiver.receive(omt.FrameType.VIDEO, timeout_ms=0)
			if not isinstance(received, omt.VideoFrame):
				break
			frame = received
		if frame is None:
			return POLL_INTERVAL

		self.video_frame = frame
		pixels = frame.packed()
		height, width = pixels.shape[0], pixels.shape[1]
		self.uploader.upload(image, pixels, width, height, flip=item.is_flipped, bgra=True)
		return POLL_INTERVAL

	def can_memory_buffer(self) -> bool:
		return False

	def create_memory_buffer(self, texture_name: str, size: int):
		logging.warning("OMT does not support memory buffer. Could not create memory buffer.")

	def read_memory_buffer(self, texture_name: str, buffer):
		logging.warning("OMT does not support memory buffer. Could not read memory buffer.")

	def release(self):
		if self.receiver:
			self.receiver.__exit__(None, None, None)
