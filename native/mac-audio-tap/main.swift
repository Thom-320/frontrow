import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

enum CliAction {
    case help
    case listApps
    case capture(appQuery: String?)
}

func parseArgs() -> CliAction {
    let args = Array(CommandLine.arguments.dropFirst())
    var appQuery: String?
    var i = 0
    while i < args.count {
        let a = args[i]
        if a == "-h" || a == "--help" {
            return .help
        } else if a == "--list-apps" {
            return .listApps
        } else if a == "--app", i + 1 < args.count {
            appQuery = args[i + 1]
            i += 1
        } else if a.hasPrefix("--app=") {
            appQuery = String(a.dropFirst("--app=".count))
        }
        i += 1
    }
    return .capture(appQuery: appQuery)
}

func printHelp() {
    let msg = """
    frontrow-audio-tap — zero-driver macOS system/app audio tap via ScreenCaptureKit

    Writes 16 kHz mono signed 16-bit little-endian PCM (s16le) to stdout.

    Usage:
      frontrow-audio-tap [--app <name>] [--list-apps] [--help]

    Options:
      --app <name>   Capture only audio from matching running application (case-insensitive)
      --list-apps    List capturable running applications and exit
      --help         Show this message and exit
    """
    FileHandle.standardError.write(Data((msg + "\n").utf8))
}

final class AudioTapOutput: NSObject, SCStreamOutput, SCStreamDelegate {
    private let stdout = FileHandle.standardOutput

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, CMSampleBufferDataIsReady(sampleBuffer) else { return }
        guard let fmtDesc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbdPtr = CMAudioFormatDescriptionGetStreamBasicDescription(fmtDesc) else { return }
        let asbd = asbdPtr.pointee

        var blockBuffer: CMBlockBuffer?
        var ablSizeNeeded = 0
        CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: &ablSizeNeeded,
            bufferListOut: nil,
            bufferListSize: 0,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: &blockBuffer
        )
        guard ablSizeNeeded > 0 else { return }
        let rawPtr = UnsafeMutableRawPointer.allocate(byteCount: ablSizeNeeded, alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { rawPtr.deallocate() }
        let ablPtr = rawPtr.bindMemory(to: AudioBufferList.self, capacity: 1)

        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: ablPtr,
            bufferListSize: ablSizeNeeded,
            blockBufferAllocator: kCFAllocatorDefault,
            blockBufferMemoryAllocator: kCFAllocatorDefault,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuffer
        )
        guard status == noErr else { return }

        let buffers = UnsafeMutableAudioBufferListPointer(ablPtr)
        guard let first = buffers.first, let mData = first.mData, first.mDataByteSize > 0 else { return }

        let isFloat = (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let bits = Int(asbd.mBitsPerChannel)

        if !isFloat && bits == 16 && first.mNumberChannels == 1 {
            let data = Data(bytes: mData, count: Int(first.mDataByteSize))
            try? stdout.write(contentsOf: data)
            return
        }

        if isFloat && bits == 32 {
            let frameCount = CMSampleBufferGetNumSamples(sampleBuffer)
            guard frameCount > 0 else { return }
            var out = Data(count: frameCount * 2)
            let channelCount = Int(max(1, first.mNumberChannels))
            let floatPtr = mData.bindMemory(to: Float.self, capacity: frameCount * channelCount)
            out.withUnsafeMutableBytes { rawOut in
                let dst = rawOut.bindMemory(to: Int16.self)
                for f in 0..<frameCount {
                    var sum: Float = 0
                    if buffers.count > 1 && channelCount == 1 {
                        for b in 0..<buffers.count {
                            if let chPtr = buffers[b].mData?.bindMemory(to: Float.self, capacity: frameCount) {
                                sum += chPtr[f]
                            }
                        }
                        sum /= Float(buffers.count)
                    } else {
                        for c in 0..<channelCount {
                            sum += floatPtr[f * channelCount + c]
                        }
                        sum /= Float(channelCount)
                    }
                    let clamped = max(-1.0, min(1.0, sum))
                    dst[f] = Int16(clamped * 32767.0).littleEndian
                }
            }
            try? stdout.write(contentsOf: out)
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        FileHandle.standardError.write(Data("SCStream stopped: \(error.localizedDescription)\n".utf8))
        exit(1)
    }
}

let action = parseArgs()
switch action {
case .help:
    printHelp()
    exit(0)
case .listApps, .capture:
    break
}

var activeStream: SCStream?
let sem = DispatchSemaphore(value: 0)

signal(SIGINT) { _ in
    activeStream?.stopCapture { _ in exit(0) }
    exit(0)
}
signal(SIGTERM) { _ in
    activeStream?.stopCapture { _ in exit(0) }
    exit(0)
}

Task {
    do {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        if case .listApps = action {
            for app in content.applications.sorted(by: { $0.applicationName.lowercased() < $1.applicationName.lowercased() }) {
                print("\(app.applicationName) (\(app.bundleIdentifier)) pid=\(app.processID)")
            }
            sem.signal()
            return
        }

        guard let display = content.displays.first else {
            FileHandle.standardError.write(Data("Error: no display available for ScreenCaptureKit.\n".utf8))
            exit(1)
        }

        var filter: SCContentFilter
        if case .capture(let query) = action, let q = query, !q.isEmpty {
            let matching = content.applications.filter {
                $0.applicationName.localizedCaseInsensitiveContains(q) ||
                    $0.bundleIdentifier.localizedCaseInsensitiveContains(q)
            }
            guard !matching.isEmpty else {
                FileHandle.standardError.write(Data("Error: no running app matched '\(q)'.\n".utf8))
                exit(1)
            }
            filter = SCContentFilter(display: display, including: matching, exceptingWindows: [])
        } else {
            let selfPid = ProcessInfo.processInfo.processIdentifier
            let selfApps = content.applications.filter { $0.processID == selfPid }
            filter = SCContentFilter(display: display, excludingApplications: selfApps, exceptingWindows: [])
        }

        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.excludesCurrentProcessAudio = true
        cfg.sampleRate = 16000
        cfg.channelCount = 1
        cfg.width = 2
        cfg.height = 2
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)

        let tapOut = AudioTapOutput()
        let stream = SCStream(filter: filter, configuration: cfg, delegate: tapOut)
        let audioQ = DispatchQueue(label: "frontrow.audio.tap")
        try stream.addStreamOutput(tapOut, type: .audio, sampleHandlerQueue: audioQ)
        try await stream.startCapture()
        activeStream = stream
        FileHandle.standardError.write(Data("frontrow-audio-tap: capturing 16kHz mono PCM16...\n".utf8))
    } catch {
        FileHandle.standardError.write(Data("ScreenCaptureKit error: \(error.localizedDescription)\n".utf8))
        exit(1)
    }
}

if case .listApps = action {
    sem.wait()
} else {
    dispatchMain()
}
