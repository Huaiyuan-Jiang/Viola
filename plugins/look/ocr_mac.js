// look ocr on macOS, the reading step: read every png in a folder with the text recognizer that is part of macOS (Vision), write UTF-8 JSON.
// The counterpart of ocr.ps1, same arguments and same answer. Run by: osascript -l JavaScript ocr_mac.js -Dir folder -Out result.json [-Lang zh-Hans-CN]
// Keep this file pure ASCII: osascript guesses the encoding of a script file.
// It always ends with 0 once the answer is written: {lang, rows}, {error: 'nolang', have} or {error: 'unsupported', detail}.
// Places are pixels from the top left corner (Vision itself counts from the bottom left, 0 to 1).
ObjC.import('Foundation');
ObjC.import('AppKit');   // also brings the field names of CGRect, without them a rectangle comes back empty
ObjC.import('Vision');

const ACCURATE = 0;      // VNRequestTextRecognitionLevelAccurate: written out, Vision carries no table of its names for scripts
const SMALLEST = 0.01;   // of the picture's height; the default 1/32 misses subtitles when the whole of an upright film is read
const USUAL = ['zh-Hans', 'zh-Hant', 'en-US'];

const none = x => x === undefined || x === null || (typeof x.isNil === 'function' && x.isNil());
const words = x => none(x) ? '' : String(ObjC.unwrap(x) || '');

function save(out, answer) {
  if (!$(JSON.stringify(answer)).writeToFileAtomicallyEncodingError($(out), true, 4, null)) throw new Error('cannot write the result file');   // 4: UTF-8
}

function known() {
  try {   // macOS 12 and later
    const got = ObjC.deepUnwrap($.VNRecognizeTextRequest.alloc.init.supportedRecognitionLanguagesAndReturnError(null));
    if (Array.isArray(got) && got.length) return got.map(String);
  } catch (e) { /* asked the older way below */ }
  try {
    const kind = $.VNRecognizeTextRequest;
    const got = ObjC.deepUnwrap(kind.supportedRecognitionLanguagesForTextRecognitionLevelRevisionError(ACCURATE, kind.currentRevision, null));
    if (Array.isArray(got) && got.length) return got.map(String);
  } catch (e) { /* taken as the usual ones */ }
  return USUAL;
}

// The languages to read with, the main one first; [] when this Mac cannot read the one asked for. zh-Hans-CN, zh-TW and the like are Windows names.
function pick(lang, have) {
  const same = (a, b) => a.toLowerCase() === b.toLowerCase();
  const start = s => s.toLowerCase().split('-')[0];
  let first = USUAL[0];
  if (lang) {
    first = have.find(h => same(h, lang));
    if (!first && start(lang) === 'zh') first = /^zh-(hant|tw|hk|mo)/i.test(lang) ? 'zh-Hant' : 'zh-Hans';
    if (!first) first = have.find(h => start(h) === start(lang));
  }
  if (!first || !have.some(h => same(h, first))) return [];
  const rest = start(first) === 'zh' ? USUAL : ['en-US'];   // Chinese goes with English only, any other language with English
  return [first, ...rest.filter(r => r !== first && have.some(h => same(h, r)))];
}

function ask(path, languages, cpu) {
  const request = $.VNRecognizeTextRequest.alloc.init;
  request.recognitionLevel = ACCURATE;
  request.usesLanguageCorrection = true;
  request.minimumTextHeight = SMALLEST;
  request.recognitionLanguages = $(languages);
  if (cpu) request.usesCPUOnly = true;
  const handler = $.VNImageRequestHandler.alloc.initWithURLOptions($.NSURL.fileURLWithPath($(path)), $.NSDictionary.dictionary);
  const error = $();
  if (handler.performRequestsError($.NSArray.arrayWithObject(request), error)) return {request};
  let why = '';
  try { why = words(error.localizedDescription); } catch (e) { /* told without the reason */ }
  return {why: why || 'the system could not read this picture'};
}

// [x, y, width, height] of what was read, 0 to 1 from the bottom left; null when the place cannot be told.
function place(seen) {
  try {
    const b = seen.boundingBox, got = [b.origin.x, b.origin.y, b.size.width, b.size.height].map(Number);
    if (got.every(n => isFinite(n))) return got;
  } catch (e) { /* read from its words below */ }
  try {   // NSRect: {{0.1, 0.2}, {0.3, 0.4}}
    const said = words(seen.valueForKey('boundingBox').description);
    const got = (said.slice(said.indexOf('{')).match(/-?\d+(?:\.\d+)?(?:e[-+]?\d+)?/gi) || []).map(Number);
    if (got.length === 4) return got;
  } catch (e) { /* no place */ }
  return null;
}

// Vision hands back pieces, a line with a wide gap in it as two. Top to bottom, left to right, the pieces of one line put together as Windows does.
function inLines(pieces) {
  const rows = [], tall = p => p.bottom - p.top, middle = p => (p.top + p.bottom) / 2;
  for (const p of pieces.filter(q => q.top !== undefined).sort((a, b) => middle(a) - middle(b))) {
    const row = rows.find(r => Math.abs(middle(r[0]) - middle(p)) < Math.min(tall(r[0]), tall(p)) / 2);
    if (row) row.push(p); else rows.push([p]);
  }
  const lines = [];
  for (const row of rows) {
    let last = null;
    for (const p of row.sort((a, b) => a.left - b.left)) {
      const low = last && Math.min(tall(last), tall(p)), high = last && Math.max(tall(last), tall(p));
      if (last && p.left - last.right < 2 * low && high < 1.6 * low) {
        last.text += ' ' + p.text;
        last.right = Math.max(last.right, p.right);
        last.top = Math.min(last.top, p.top);
        last.bottom = Math.max(last.bottom, p.bottom);
      } else lines.push(last = p);
    }
  }
  return [...lines, ...pieces.filter(q => q.top === undefined)];
}

function read(path, languages, state) {
  const picture = $.NSImageRep.imageRepWithContentsOfFile($(path));
  const width = none(picture) ? 0 : Number(picture.pixelsWide), height = none(picture) ? 0 : Number(picture.pixelsHigh);
  if (!(width > 0 && height > 0)) return {why: 'the picture does not open'};
  let got = ask(path, languages, state.cpu);
  if (got.why && !state.cpu) {   // a Mac without a usable graphics chip (a virtual machine): the same on the processor, and so for the rest
    const again = ask(path, languages, true);
    if (!again.why) { state.cpu = true; got = again; }
  }
  if (got.why) return got;
  const found = got.request.results, count = none(found) ? 0 : Number(found.count);
  const px = (n, most) => Math.round(Math.min(most, Math.max(0, n)) * 10) / 10;
  const pieces = [];
  for (let i = 0; i < count; i++) {
    const seen = found.objectAtIndex(i), best = seen.topCandidates(1);
    const text = none(best) || Number(best.count) < 1 ? '' : words(best.objectAtIndex(0).string);
    if (!text.trim()) continue;
    const at = place(seen);
    pieces.push(at ? {text, left: px(at[0] * width, width), right: px((at[0] + at[2]) * width, width),
      top: px((1 - at[1] - at[3]) * height, height), bottom: px((1 - at[1]) * height, height)} : {text});
  }
  return {width, height, lines: inLines(pieces)};
}

function run(argv) {
  const given = {};
  for (let i = 0; i + 1 < argv.length; i += 2) given[argv[i]] = argv[i + 1];
  const dir = given['-Dir'], out = given['-Out'], lang = given['-Lang'] || '';
  if (!dir || !out) throw new Error('-Dir and -Out are needed');
  try {
    const have = known(), languages = pick(lang, have);
    if (!languages.length) { save(out, {error: 'nolang', have}); return; }
    const names = ObjC.deepUnwrap($.NSFileManager.defaultManager.contentsOfDirectoryAtPathError($(dir), null)) || [];
    const rows = [], state = {cpu: false};
    let why = '';
    for (const name of names.map(String).filter(n => /\.png$/i.test(n)).sort()) {
      let got;
      try { got = read(dir + '/' + name, languages, state); } catch (e) { got = {why: String(e && e.message || e)}; }
      if (got.why) why = got.why;   // left out of the rows: look ocr tells how many were not read
      else rows.push({name, width: got.width, height: got.height, lines: got.lines});
    }
    save(out, !rows.length && why ? {error: 'unsupported', detail: why} : {lang: languages[0], rows});
  } catch (e) {
    save(out, {error: 'unsupported', detail: String(e && e.message || e)});
  }
}
