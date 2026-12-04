import Foundation
import ImageIO
import Vision

func recognizeText(path: String) {
    let url = URL(fileURLWithPath: path)
    guard
        let source = CGImageSourceCreateWithURL(url as CFURL, nil),
        let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
    else {
        fputs("Could not load image: \(path)\n", stderr)
        return
    }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["en-US"]

    let handler = VNImageRequestHandler(cgImage: image, options: [:])
    do {
        try handler.perform([request])
    } catch {
        fputs("OCR failed for \(path): \(error)\n", stderr)
        return
    }

    guard let observations = request.results else {
        return
    }

    for observation in observations {
        if let text = observation.topCandidates(1).first?.string {
            print(text)
        }
    }
}

for path in CommandLine.arguments.dropFirst() {
    recognizeText(path: path)
}
