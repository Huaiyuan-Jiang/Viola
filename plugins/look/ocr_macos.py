"""macOS 原生 Apple Vision 离线文字识别引擎（Vision.VNRecognizeTextRequest + CoreGraphics）。

零模型下载、零第三方依赖，调用系统自带 /usr/bin/swiftc（首次编译缓存到工作目录内的草稿缓存子目录，后续直接运行编译产物；若 swiftc 不可用则回退 swift 或 ocr_linux.py）。

命令行约定（与 ocr.ps1 / find.ps1 / ocr_linux.py 保持 100% 一致的输出 JSON 与退出码）：
  批量目录（look ocr）：python -B ocr_macos.py --dir <目录> --out <输出.json> [--lang ...] [--cache-dir <目录>]
  单图定位（gfx find）：python -B ocr_macos.py --img <图片> --out <输出.json> [--lang ...] [--cache-dir <目录>]
"""
import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

SWIFT_SOURCE = r'''
import Foundation
import Vision
import ImageIO
import CoreGraphics

struct Args {
    var dirPath: String?
    var imgPath: String?
    var outPath: String?
    var lang: String = ""
}

func parseArgs() -> Args {
    var a = Args()
    let argv = CommandLine.arguments
    var i = 1
    while i < argv.count {
        let key = argv[i]
        if key == "--dir", i + 1 < argv.count {
            a.dirPath = argv[i + 1]
            i += 2
        } else if key == "--img", i + 1 < argv.count {
            a.imgPath = argv[i + 1]
            i += 2
        } else if key == "--out", i + 1 < argv.count {
            a.outPath = argv[i + 1]
            i += 2
        } else if key == "--lang", i + 1 < argv.count {
            a.lang = argv[i + 1]
            i += 2
        } else {
            i += 1
        }
    }
    return a
}

func resolveLanguages(_ raw: String) -> (String, [String]) {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty {
        return ("zh-Hans", ["zh-Hans", "en-US"])
    }
    let low = trimmed.lowercased()
    if low.hasPrefix("zh-hant") || low.hasPrefix("zh-tw") || low.hasPrefix("zh-hk") {
        return ("zh-Hant", ["zh-Hant", "zh-Hans", "en-US"])
    }
    if low.hasPrefix("zh") {
        return ("zh-Hans", ["zh-Hans", "en-US"])
    }
    if low.hasPrefix("en") {
        return ("en-US", ["en-US", "zh-Hans"])
    }
    if low.hasPrefix("ja") {
        return ("ja-JP", ["ja-JP", "en-US"])
    }
    if low.hasPrefix("ko") {
        return ("ko-KR", ["ko-KR", "en-US"])
    }
    return (trimmed, [trimmed, "zh-Hans", "en-US"])
}

func round2(_ v: Double) -> Double {
    return (v * 100.0).rounded() / 100.0
}

func round4(_ v: Double) -> Double {
    return (v * 10000.0).rounded() / 10000.0
}

func toTopLeft(_ box: CGRect, width W: Double, height H: Double) -> (Double, Double, Double, Double) {
    let x = max(0.0, min(W, Double(box.origin.x) * W))
    let y = max(0.0, min(H, (1.0 - Double(box.origin.y) - Double(box.size.height)) * H))
    let w = max(1.0, min(W - x, Double(box.size.width) * W))
    let h = max(1.0, min(H - y, Double(box.size.height) * H))
    return (x, y, w, h)
}

func loadCGImage(_ path: String) -> CGImage? {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
    return CGImageSourceCreateImageAtIndex(src, 0, nil)
}

struct RawLine {
    let text: String
    let x: Double
    let y: Double
    let w: Double
    let h: Double
    let words: [[String: Any]]
}

let tokenRegex = try! NSRegularExpression(pattern: "[A-Za-z0-9']+|\\S", options: [])

func recognize(path: String, langs: [String], withWords: Bool) throws -> (Int, Int, [RawLine]) {
    guard let cg = loadCGImage(path) else {
        throw NSError(domain: "ViolaOCR", code: 1, userInfo: [NSLocalizedDescriptionKey: "无法读取图片: \(path)"])
    }
    let W = Double(cg.width)
    let H = Double(cg.height)
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = true
    req.recognitionLanguages = langs
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    try handler.perform([req])
    let results = req.results ?? []
    var lines: [RawLine] = []
    for obs in results {
        guard let cand = obs.topCandidates(1).first else { continue }
        let text = cand.string.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { continue }
        let (lx, ly, lw, lh) = toTopLeft(obs.boundingBox, width: W, height: H)
        var words: [[String: Any]] = []
        if withWords {
            let ns = cand.string as NSString
            let matches = tokenRegex.matches(in: cand.string, options: [], range: NSRange(location: 0, length: ns.length))
            let totalLen = max(1, ns.length)
            for m in matches {
                let tok = ns.substring(with: m.range)
                var wx = lx + lw * (Double(m.range.location) / Double(totalLen))
                var wy = ly
                var ww = max(1.0, lw * (Double(m.range.length) / Double(totalLen)))
                var wh = lh
                if let swiftRange = Range(m.range, in: cand.string),
                   let rectObs = try? cand.boundingBox(for: swiftRange) {
                    let b = toTopLeft(rectObs.boundingBox, width: W, height: H)
                    wx = b.0; wy = b.1; ww = b.2; wh = b.3
                }
                words.append([
                    "text": tok,
                    "x": round2(wx),
                    "y": round2(wy),
                    "w": round2(ww),
                    "h": round2(wh)
                ])
            }
        }
        lines.append(RawLine(text: text, x: lx, y: ly, w: lw, h: lh, words: words))
    }
    lines.sort { a, b in
        let band = max(4.0, min(a.h, b.h) * 0.5)
        if abs(a.y - b.y) <= band {
            return a.x < b.x
        }
        return a.y < b.y
    }
    return (cg.width, cg.height, lines)
}

func writeJson(_ obj: Any, to path: String) throws {
    let data = try JSONSerialization.data(withJSONObject: obj, options: [])
    let url = URL(fileURLWithPath: path)
    try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try data.write(to: url, options: .atomic)
}

let args = parseArgs()
guard let outPath = args.outPath, !outPath.isEmpty else {
    fputs("missing --out\n", stderr)
    exit(2)
}

let (langTag, langs) = resolveLanguages(args.lang)

do {
    if let imgPath = args.imgPath {
        let (w, h, lines) = try recognize(path: imgPath, langs: langs, withWords: true)
        let outLines: [[String: Any]] = lines.map { ln in
            [
                "text": ln.text,
                "words": ln.words
            ]
        }
        try writeJson([
            "lang": langTag,
            "width": w,
            "height": h,
            "lines": outLines
        ] as [String: Any], to: outPath)
    } else if let dirPath = args.dirPath {
        let fm = FileManager.default
        let names = try fm.contentsOfDirectory(atPath: dirPath)
            .filter { $0.lowercased().hasSuffix(".png") }
            .sorted()
        var rows: [[String: Any]] = []
        for name in names {
            let full = (dirPath as NSString).appendingPathComponent(name)
            do {
                let (w, h, lines) = try recognize(path: full, langs: langs, withWords: false)
                let outLines: [[String: Any]] = lines.map { ln in
                    [
                        "text": ln.text,
                        "left": round2(ln.x),
                        "right": round2(ln.x + ln.w)
                    ]
                }
                rows.append([
                    "name": name,
                    "width": w,
                    "height": h,
                    "lines": outLines
                ])
            } catch {
                rows.append([
                    "name": name,
                    "width": 0,
                    "height": 0,
                    "lines": []
                ])
            }
        }
        try writeJson([
            "lang": langTag,
            "rows": rows
        ] as [String: Any], to: outPath)
    } else {
        try writeJson(["error": "usage", "detail": "需要 --img 或 --dir 参数"], to: outPath)
        exit(2)
    }
} catch {
    try? writeJson(["error": "vision_failed", "detail": String(describing: error)], to: outPath)
    exit(1)
}
'''


def _cache_dir(out_path, cache_dir=None):
    base = Path(cache_dir).resolve() if cache_dir else Path(out_path).resolve().parent / '.vision_ocr_cache'
    base.mkdir(parents=True, exist_ok=True)
    return base


def _source_hash():
    return hashlib.sha256(SWIFT_SOURCE.encode('utf-8')).hexdigest()[:16]


def _ensure_helper(cache):
    """编译并缓存 Swift Apple Vision 原生可执行文件（仅在工作目录内缓存）；不可编译时回退 swift 解释执行。"""
    digest = _source_hash()
    bin_path = cache / f'vision-ocr-{digest}'
    if bin_path.is_file() and os.access(bin_path, os.X_OK):
        return [str(bin_path)]
    src_path = cache / f'vision-ocr-{digest}.swift'
    if not src_path.is_file() or src_path.read_text(encoding='utf-8') != SWIFT_SOURCE:
        tmp_src = cache / f'.vision-ocr-{digest}.{os.getpid()}.{secrets.token_hex(6)}.swift'
        try:
            tmp_src.write_text(SWIFT_SOURCE, encoding='utf-8')
            os.replace(tmp_src, src_path)
        finally:
            try:
                tmp_src.unlink(missing_ok=True)
            except OSError:
                pass
    swiftc = shutil.which('swiftc') or ('/usr/bin/swiftc' if os.path.isfile('/usr/bin/swiftc') else None)
    if swiftc:
        tmp_bin = cache / f'.vision-ocr-{digest}.{os.getpid()}.{secrets.token_hex(6)}.bin'
        try:
            res = subprocess.run(
                [swiftc, '-O', str(src_path), '-o', str(tmp_bin)],
                capture_output=True,
                text=True,
                timeout=120,
                creationflags=HIDE,
            )
            if res.returncode == 0 and tmp_bin.is_file():
                os.chmod(tmp_bin, 0o755)
                os.replace(tmp_bin, bin_path)
                return [str(bin_path)]
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            try:
                tmp_bin.unlink(missing_ok=True)
            except OSError:
                pass
    swift = shutil.which('swift') or ('/usr/bin/swift' if os.path.isfile('/usr/bin/swift') else None)
    if swift:
        return [swift, str(src_path)]
    return None


def _fallback_linux(args):
    linux_script = Path(__file__).resolve().with_name('ocr_linux.py')
    if not linux_script.is_file():
        return None
    cmd = [sys.executable, '-B', str(linux_script), '--out', args.out]
    if args.img:
        cmd += ['--img', args.img]
    elif args.dir:
        cmd += ['--dir', args.dir]
    if args.lang:
        cmd += ['--lang', args.lang]
    res = subprocess.run(cmd, creationflags=HIDE)
    return res.returncode


def _write_error(out_path, code, detail):
    if not out_path:
        return
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'error': code, 'detail': detail}, ensure_ascii=False), encoding='utf-8')


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog='ocr_macos.py')
    ap.add_argument('--dir')
    ap.add_argument('--img')
    ap.add_argument('--out', required=True)
    ap.add_argument('--lang', default='')
    ap.add_argument('--cache-dir', dest='cache_dir', default=None)
    args = ap.parse_args(argv)

    if sys.platform != 'darwin':
        rc = _fallback_linux(args)
        if rc is not None:
            return rc
        _write_error(args.out, 'unsupported', 'ocr_macos.py 仅支持 macOS')
        return 4

    try:
        cache = _cache_dir(args.out, args.cache_dir)
        helper = _ensure_helper(cache)
    except OSError:
        helper = None
    if not helper:
        rc = _fallback_linux(args)
        if rc is not None:
            return rc
        _write_error(args.out, 'unsupported', '系统未找到 Swift 工具链（/usr/bin/swiftc 或 swift），无法调用 Apple Vision OCR。')
        return 4

    cmd = [*helper, '--out', args.out]
    if args.img:
        cmd += ['--img', args.img]
    elif args.dir:
        cmd += ['--dir', args.dir]
    else:
        _write_error(args.out, 'usage', '需要 --img 或 --dir 参数')
        return 2
    if args.lang:
        cmd += ['--lang', args.lang]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, creationflags=HIDE)
    except (OSError, subprocess.SubprocessError) as exc:
        rc = _fallback_linux(args)
        if rc is not None:
            return rc
        _write_error(args.out, 'vision_failed', f'调用 Apple Vision OCR 失败：{exc}')
        return 1

    if res.returncode != 0 and not Path(args.out).is_file():
        rc = _fallback_linux(args)
        if rc is not None:
            return rc
        _write_error(args.out, 'vision_failed', (res.stderr or res.stdout or 'Apple Vision OCR 返回非零退出码').strip()[:300])
        return res.returncode or 1
    return res.returncode


if __name__ == '__main__':
    sys.exit(main())
