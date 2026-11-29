SWIFTC ?= swiftc

frontrow-audio-tap: main.swift
	$(SWIFTC) -O main.swift -o frontrow-audio-tap \
		-framework ScreenCaptureKit \
		-framework CoreMedia \
		-framework AVFoundation \
		-framework Foundation

clean:
	rm -f frontrow-audio-tap
