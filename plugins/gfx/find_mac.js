// gfx find / gfx mark --find on a Mac, the reading step: read one image with the text recognizer that is part of macOS (Vision)
// and print every line with the box of each word (pixels, from the top left) as JSON, the same shape find.ps1 writes.
// Keep this file pure ASCII: osascript guesses the encoding of a script file. What is printed is ASCII too (other letters as escapes).
// Run as: osascript -l JavaScript find_mac.js IMAGE WIDTH HEIGHT
ObjC.import('Foundation');
ObjC.import('Vision');

function plain(o) {
  return Array.from(JSON.stringify(o), c => c.length === 1 && c.charCodeAt(0) < 127 ? c
    : c.split('').map(u => '\\' + 'u' + ('0000' + u.charCodeAt(0).toString(16)).slice(-4)).join('')).join('');
}

// One Chinese character is one word, letters and digits that touch are one word: cut the way the Windows recognizer cuts.
const letter = n => (n > 47 && n < 58) || (n > 64 && n < 91) || (n > 96 && n < 123) || (n > 191 && n < 592);
const joint = n => [39, 37, 44, 45, 46, 58, 8217].includes(n);   // ' % , - . : and the curly apostrophe
function pieces(text) {
  const out = [];
  for (let i = 0; i < text.length;) {
    const n = text.charCodeAt(i);
    let j = i + 1;
    if (letter(n)) {
      while (j < text.length && (letter(text.charCodeAt(j)) || (joint(text.charCodeAt(j)) && j + 1 < text.length && letter(text.charCodeAt(j + 1))))) j++;
    } else if (n >= 0xd800 && n < 0xdc00) j = Math.min(text.length, i + 2);
    if (text.slice(i, j).trim()) out.push([i, text.slice(i, j)]);
    i = j;
  }
  return out;
}

const wide = s => Array.from(s).reduce((sum, c) => sum + (c.charCodeAt(0) > 0x2e7f ? 2 : 1), 0);

function run(argv) {
  try {
    const url = $.NSURL.fileURLWithPath(argv[0]), W = Number(argv[1]), H = Number(argv[2]);
    const request = $.VNRecognizeTextRequest.alloc.init;
    request.recognitionLevel = 0;   // accurate
    request.usesLanguageCorrection = true;
    request.recognitionLanguages = $(['zh-Hans', 'en-US']);
    const handler = $.VNImageRequestHandler.alloc.initWithURLOptions(url, $({}));
    const why = $();
    if (!handler.performRequestsError($([request]), why)) return plain({error: 'failed', detail: why.isNil() ? '' : String(why.localizedDescription.js)});
    const found = request.results, n = found.isNil() ? 0 : Number(found.count), lines = [];
    const box = b => ({x: b.origin.x * W, y: (1 - b.origin.y - b.size.height) * H, w: b.size.width * W, h: b.size.height * H});   // Vision counts from the bottom left
    for (let i = 0; i < n; i++) {
      const seen = found.objectAtIndex(i), best = seen.topCandidates(1);
      if (!Number(best.count)) continue;
      const got = best.objectAtIndex(0), text = got.string.js, whole = box(seen.boundingBox), words = [], all = wide(text) || 1;
      for (const [at, part] of pieces(text)) {
        let b = null;
        try {
          const r = got.boundingBoxForRangeError($.NSMakeRange(at, part.length), $());
          if (!r.isNil()) b = box(r.boundingBox);
        } catch (e) { b = null; }
        // no box for this word, or the box of the whole line came back: place it by where it stands in the line
        if (!b || !(b.w > 0) || (part.length < text.length && b.w > whole.w * 0.98)) {
          b = {x: whole.x + whole.w * wide(text.slice(0, at)) / all, y: whole.y, w: whole.w * wide(part) / all, h: whole.h};
        }
        words.push({text: part, x: b.x, y: b.y, w: b.w, h: b.h});
      }
      if (words.length) lines.push({text: text, words: words});
    }
    lines.sort((a, b) => a.words[0].y - b.words[0].y);
    return plain({lang: 'zh-Hans', width: W, height: H, lines: lines});
  } catch (e) {
    return plain({error: 'unsupported', detail: String((e && e.message) || e)});
  }
}
