import AVFoundation
import SwiftUI

/// Minimal background-safe iOS audio uploader for Frontrow (streams 6 s 16 kHz mono WAV chunks).
@MainActor
final class FrontrowAudioUploader: ObservableObject {
    @Published var isRecording = false
    @Published var chunksSent = 0
    @Published var statusText = "Ready"

    private let engine = AVAudioEngine()
    private var converter: AVAudioConverter?
    private let targetFormat = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    private var pcmBuffer = Data()
    private var chunkStartMs: Int64 = 0
    private var sessionId: String = ""

    var baseURL: URL = URL(string: "https://your-frontrow-host")!
    var token: String = ""

    func start(title: String = "iOS Pocket Session") async {
        do {
            let av = AVAudioSession.sharedInstance()
            try av.setCategory(.playAndRecord, mode: .spokenAudio, options: [.defaultToSpeaker, .allowBluetoothHFP])
            try av.setActive(true)

            sessionId = try await createSession(title: title)
            let input = engine.inputNode
            let hwFormat = input.outputFormat(forBus: 0)
            converter = AVAudioConverter(from: hwFormat, to: targetFormat)
            chunkStartMs = Int64(Date().timeIntervalSince1970 * 1000)
            pcmBuffer.removeAll(keepingCapacity: true)

            input.installTap(onBus: 0, bufferSize: 4096, format: hwFormat) { [weak self] buffer, _ in
                self?.handleAudioBuffer(buffer)
            }
            try engine.start()
            isRecording = true
            statusText = "Recording (background-safe)"
        } catch {
            statusText = "Error: \(error.localizedDescription)"
        }
    }

    func stop() {
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        flushChunk()
        isRecording = false
        statusText = "Stopped (\(chunksSent) chunks)"
    }

    private func handleAudioBuffer(_ buffer: AVAudioPCMBuffer) {
        guard let converter else { return }
        let ratio = targetFormat.sampleRate / buffer.format.sampleRate
        let outFrames = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 16
        guard let outBuf = AVAudioPCMBuffer(pcmFormat: targetFormat, frameCapacity: outFrames) else { return }
        var error: NSError?
        var consumed = false
        converter.convert(to: outBuf, error: &error) { _, outStatus in
            if consumed {
                outStatus.pointee = .noDataNow
                return nil
            }
            consumed = true
            outStatus.pointee = .haveData
            return buffer
        }
        guard error == nil, outBuf.frameLength > 0, let ch = outBuf.int16ChannelData?[0] else { return }
        let bytes = Data(bytes: ch, count: Int(outBuf.frameLength) * 2)
        Task { @MainActor in
            pcmBuffer.append(bytes)
            if pcmBuffer.count >= 16000 * 2 * 6 {
                flushChunk()
            }
        }
    }

    private func flushChunk() {
        guard !pcmBuffer.isEmpty, !sessionId.isEmpty else { return }
        let payload = makeWav(pcm16: pcmBuffer, sampleRate: 16000)
        let startMs = chunkStartMs
        pcmBuffer.removeAll(keepingCapacity: true)
        chunkStartMs = Int64(Date().timeIntervalSince1970 * 1000)
        let sid = sessionId
        Task.detached { [baseURL, token] in
            var req = URLRequest(url: baseURL.appendingPathComponent("api/sessions/\(sid)/audio"))
            req.httpMethod = "POST"
            req.httpBody = payload
            req.setValue("audio/wav", forHTTPHeaderField: "Content-Type")
            req.setValue("1", forHTTPHeaderField: "X-Frontrow")
            req.setValue(String(startMs), forHTTPHeaderField: "X-Start-Ms")
            if !token.isEmpty { req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
            _ = try? await URLSession.shared.data(for: req)
            await MainActor.run { self.chunksSent += 1 }
        }
    }

    private func createSession(title: String) async throws -> String {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/sessions"))
        req.httpMethod = "POST"
        req.httpBody = try JSONSerialization.data(withJSONObject: ["title": title])
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("1", forHTTPHeaderField: "X-Frontrow")
        if !token.isEmpty { req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        let (data, _) = try await URLSession.shared.data(for: req)
        let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        return obj?["id"] as? String ?? ""
    }

    private func makeWav(pcm16: Data, sampleRate: UInt32) -> Data {
        var header = Data()
        func u32(_ v: UInt32) { var le = v.littleEndian; header.append(Data(bytes: &le, count: 4)) }
        func u16(_ v: UInt16) { var le = v.littleEndian; header.append(Data(bytes: &le, count: 2)) }
        header.append(Data("RIFF".utf8)); u32(36 + UInt32(pcm16.count))
        header.append(Data("WAVEfmt ".utf8)); u32(16); u16(1); u16(1)
        u32(sampleRate); u32(sampleRate * 2); u16(2); u16(16)
        header.append(Data("data".utf8)); u32(UInt32(pcm16.count))
        return header + pcm16
    }
}
