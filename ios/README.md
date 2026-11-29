# iOS Background Recording & Lock-Screen Photo Guide

Mobile Safari suspends `AudioContext` when you lock the iPhone screen. Frontrow gives you two ways around it:

1. **In the PWA (Zero install):** Keep the **Keep-alive audio** toggle enabled before starting, or keep your screen dim using Screen Wake Lock (built in).
2. **True Screen-Locked Pocket Recording (`FrontrowRecorder.swift`):**
   Build a minimal SwiftUI app in Xcode (5 minutes) using `FrontrowRecorder.swift`:
   1. Create an iOS App project in Xcode (`FrontrowMobile`).
   2. Under **Signing & Capabilities → Background Modes**, enable **Audio, AirPlay, and Picture in Picture**.
   3. Add `NSMicrophoneUsageDescription` in `Info.plist`.
   4. Drop `FrontrowRecorder.swift` into your project and set your `FRONTROW_URL` and `FRONTROW_TOKEN`.

   Because it configures `AVAudioSession` with `.playAndRecord` + `.allowBluetoothHFP`, recording keeps running smoothly with the screen off in your pocket and streams 6-second WAV chunks to `/api/sessions/<id>/audio`.

## Instant Board Photo via iOS Shortcuts (Lock Screen / Action Button)

1. Open **Shortcuts** → New Shortcut (**Snap Board to Frontrow**).
2. Add **Take Photo** (turn off *Show Camera Preview* if desired, or resize to `1600 px` width).
3. Add **Get Contents of URL**:
   - URL: `https://<your-frontrow-host>/api/sessions/<session-id>/photo` *(or use the PWA Snap button directly)*
   - Method: `POST`
   - Headers: `Authorization: Bearer <FRONTROW_TOKEN>`, `X-Frontrow: 1`, `Content-Type: image/jpeg`
   - Request Body: `File` → select the resized JPEG.
