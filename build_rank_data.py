"""Learned ranking: collect, for every training crown whose right file is known, the program's
closest candidates with everything measured about each (and which one is right)."""
import sys, os, csv, glob, pickle, re, numpy as np, cv2
sys.path.insert(0, '/home/claude/crown_matcher')
import crown_matcher as cm, live
from pathlib import Path
batch, out = sys.argv[1], sys.argv[2]
LIB = cm.build_library('allpool', cache_dir='cache', files=sorted(Path('allpool').glob('*.stl')))
cases = {c.case for c in LIB}
nfiles = {}
for c in LIB: nfiles[c.case] = nfiles.get(c.case, 0) + 1

def items():
    """(picture name, truth case, frame, empty-surface frame or None, marker mm)"""
    if batch == 't2':
        for f in sorted(glob.glob('t2img/*.jpg')):
            truth = os.path.basename(f).split(' ')[0]
            yield os.path.basename(f), truth, cm.imread(f), None, 30.0
        return
    D = os.path.dirname(glob.glob(f'{batch}/**/samples*.csv', recursive=True)[0])
    rows = [r for f in glob.glob(os.path.join(D, 'samples*.csv')) for r in csv.DictReader(open(f, encoding='utf-8'))]
    empties = {}
    for r in rows:
        if r['right case'] == 'nofile': continue
        pic = os.path.join(D, 'pictures', r['picture'])
        if not os.path.exists(pic): continue
        img = cm.imread(pic)
        if r.get('empty surface') and r.get('crop x'):
            ep = os.path.join(D, 'pictures', r['empty surface'])
            if not os.path.exists(ep): continue
            if ep not in empties: empties[ep] = cm.imread(ep)
            fr = empties[ep].copy(); x, y = int(r['crop x']), int(r['crop y']); h, w = img.shape[:2]; fr[y:y + h, x:x + w] = img
            yield r['picture'], r['right case'], fr, empties[ep], None
        else:
            yield r['picture'], r['right case'], img, None, None

sess = live.LiveSession('/tmp/x', marker_mm=35 * 30 / 38, log=lambda m: None); sess.set_pool(LIB); sess.eliminate = False
data, last_bg, recent = [], None, []
lo, hi = int(os.environ.get('FROM', 0)), int(os.environ.get('TO', 10**6))
for k, (name, truth, frame, empty, marker) in enumerate(items()):
    if k < lo or k >= hi: continue
    if truth not in cases: continue
    if marker: sess.marker_mm = marker
    try:
        if empty is not None:
            if empty is not last_bg:
                sess.calibrate(empty); sess.empty_checked = True; sess.bg_lab = None; sess.learn_background([empty]); last_bg = empty
        else:
            sess.calibrate(frame); sess.empty_checked = False; sess.bg_lab = None; sess.learn_background([frame])
    except RuntimeError:
        continue
    sess.tracks = []; sess._analyse(frame)
    e = sess.current
    if not e or e.get('_det') is None: continue
    d = e['_det']
    spool = sess._scaled_pool(sess._pool())
    det = {}
    S, _ = cm.shape_scores([d], spool, top_k=12, details=det)
    order = [int(j) for j in np.argsort(S[0]) if np.isfinite(S[0, j])][:10]
    cands = [dict(det[(0, j)], case=spool[j].case, file=spool[j].file, S=float(S[0, j]), nfiles=nfiles.get(spool[j].case, 1)) for j in order]
    data.append(dict(batch=batch, picture=name, truth=truth, cands=cands, length=float(d.shape.length), area=float(d.shape.area),
                     size=float(sess.scale_corr), ppm=float(sess.px_per_mm), side=float(det.get(("side", 0), 0.0)), recent=list(recent[-3:])))
    recent.append(truth)
    if len(data) % 20 == 0: print(len(data), 'crowns', flush=True)
pickle.dump(data, open(out, 'wb'))
ok = sum(1 for x in data if x['cands'] and x['cands'][0]['case'] == x['truth'])
inn = sum(1 for x in data if any(c['case'] == x['truth'] for c in x['cands']))
print(f'{batch}: {len(data)} crowns | right first {ok} | right case among the 10 candidates {inn}')
