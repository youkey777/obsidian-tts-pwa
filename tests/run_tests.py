import base64, json, os, subprocess, sys, threading, time, http.server, functools, socketserver
sys.stdout.reconfigure(encoding='utf-8')  # 日本語の記号で表示が止まらないように
HERE = os.path.dirname(os.path.abspath(__file__))
# 前の版（比較用）は git から取り出す: python tests/run_tests.py [比較するコミット。既定 HEAD~1]
OLD_REF = sys.argv[1] if len(sys.argv) > 1 else 'HEAD~1'
from playwright.sync_api import sync_playwright

APP_DIR = os.path.dirname(HERE)
OLD_DIR = os.path.join(HERE, '_old')
os.makedirs(OLD_DIR, exist_ok=True)
open(os.path.join(OLD_DIR, 'old_index.html'), 'wb').write(subprocess.check_output(['git', '-C', APP_DIR, 'show', f'{OLD_REF}:index.html']))
WAV = open(os.path.join(HERE, 'short.wav'), 'rb').read()
MP3 = open(os.path.join(HERE, 'short.mp3'), 'rb').read()
ANDROID_UA = 'Mozilla/5.0 (Linux; Android 15; SM-F956Q) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Mobile Safari/537.36'
PC_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Safari/537.36'

SAMPLE = open(os.path.join(HERE, 'sample.md'), encoding='utf-8').read()

class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

def serve():
    h = functools.partial(Q, directory=APP_DIR)
    s = socketserver.ThreadingTCPServer(('127.0.0.1', 8799), h)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s

results = []
def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + ('' if cond else f'  -> {detail}'))

def make_page(browser, ua, storage, vv='ok', google='ok', gemini='ok'):
    ctx = browser.new_context(user_agent=ua)
    calls = []
    mode = {'vv': vv, 'google': google}
    def route(route, request):
        url = request.url
        if 'su-shiki.com' in url or 'tts.quest' in url:
            calls.append(('voicevox', url))
            if mode['vv'] == 'ok':
                return route.fulfill(status=200, body=WAV, headers={'content-type': 'audio/wav', 'access-control-allow-origin': '*'})
            if mode['vv'] == 'points':
                return route.fulfill(status=403, body=json.dumps({'errorMessage': 'notEnoughPoints'}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
            if mode['vv'] == 'down':
                return route.abort('connectionrefused')
            if mode['vv'] == 'badkey':
                return route.fulfill(status=403, body=json.dumps({'errorMessage': 'invalidApiKey'}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
        if 'texttospeech.googleapis.com' in url:
            body = json.loads(request.post_data or '{}')
            name = body.get('voice', {}).get('name', '')
            calls.append(('google', name))
            if mode['google'] == 'ok' or (mode['google'] == 'nochirp' and 'Neural2' in name):
                return route.fulfill(status=200, body=json.dumps({'audioContent': base64.b64encode(WAV).decode()}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
            if mode['google'] == 'nochirp':
                return route.fulfill(status=400, body=json.dumps({'error': {'code': 400, 'message': 'Voice ja-JP-Chirp3-HD-Aoede does not exist'}}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
            if mode['google'] == 'badkey':
                return route.fulfill(status=400, body=json.dumps({'error': {'code': 400, 'message': 'API key not valid. Please pass a valid API key.'}}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
        if 'generativelanguage.googleapis.com' in url:
            calls.append(('gemini', url.split('/models/')[1].split(':')[0]))
            if gemini == 'quota':
                return route.fulfill(status=429, body=json.dumps({'error': {'code': 429, 'message': 'You exceeded your current quota', 'status': 'RESOURCE_EXHAUSTED'}}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
            pcm = WAV[44:]
            return route.fulfill(status=200, body=json.dumps({'candidates': [{'content': {'parts': [{'inlineData': {'mimeType': 'audio/L16;codec=pcm;rate=24000', 'data': base64.b64encode(pcm).decode()}}]}}]}), headers={'content-type': 'application/json', 'access-control-allow-origin': '*'})
        return route.continue_()
    ctx.route('**/*', route)
    ctx.add_init_script('(() => { const s = %s; if (!sessionStorage.getItem("seeded")) { localStorage.clear(); for (const [k,v] of Object.entries(s)) localStorage.setItem(k, v); sessionStorage.setItem("seeded","1"); } })()' % json.dumps(storage))
    page = ctx.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto('http://127.0.0.1:8799/index.html')
    page.wait_for_timeout(500)
    page._mode = mode
    return ctx, page, calls, errors

def load_and_play(page, text=SAMPLE, wait_ms=6000):
    page.evaluate('t => loadText(t)', text)
    page.click('#btn-play')
    page.wait_for_timeout(wait_ms)

def logs(page):
    return page.evaluate("JSON.parse(localStorage.getItem('obs-tts-playback-log')||'[]')")

def main():
    srv = serve()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])

        # 0) v68: 区切りと間（見出し・箇条書き・番号・表が前後の文とつながらない）
        def segs_of(page, text, html=False):
            if html:
                text = page.evaluate('h => htmlClipboardToText(h)', text)
            return page.evaluate('t => { loadText(t); return tts.segments.map((x,i)=>({x, ty: tts.segmentTypes[i], g: tts._gapAfter(i)})); }', text)
        rd = lambda n: open(os.path.join(HERE, n), encoding='utf-8').read()
        ctx = browser.new_context()
        pg = ctx.new_page()
        pg.goto('http://127.0.0.1:8799/index.html'); pg.wait_for_timeout(300)
        for label, name, html in (('平文', 'patterns_plain.txt', False), ('HTML', 'patterns_html.html', True), ('Markdown', 'patterns_markdown.md', False)):
            r = segs_of(pg, rd(name), html)
            xs = [e['x'] for e in r]
            by = {e['x']: e for e in r}
            h = '散歩ワーク1、まずは靴を玄関に出そうぜ！'
            i = xs.index(h) if h in xs else -1
            check(f'0 {label}: 見出しが1つの区切りで、前後の文とつながらない', i > 0 and r[i]['ty'] == 'heading' and xs[i-1].endswith('思うわけです。') and xs[i+1].startswith('さて、'), xs[:6])
            check(f'0 {label}: 見出しの前1.1秒・あと0.7秒の間', i > 0 and r[i-1]['g'] == 1.1 and r[i]['g'] == 0.7, r[max(0,i-1):i+1])
            check(f'0 {label}: 「…？」の中で文を切らない', '「三日坊主でも大丈夫？」みたいな方には参考になると思うわけです。' in xs, xs[:4])
            check(f'0 {label}: 番号つきは1項目ずつ・番号を読む', all(k in xs for k in ('1、前の晩に靴を出す。', '2、起きたら水を飲む。', '3、５分だけ歩く。')) and by['1、前の晩に靴を出す。']['g'] == 0.7, xs[4:10])
            check(f'0 {label}: 箇条書きは1項目ずつ・記号を読まない', 'Ａさんは、雨の日にやめてしまう。' in xs and 'Ｂさんは、寝坊するとやめてしまう。' in xs and not any(c in ''.join(xs) for c in '•●■・[]'.replace('・', '')), xs)
            check(f'0 {label}: 出典の（R）を読まない・人名の「・」で切らない', 'さて、研究者のジョン・スミス先生は、次の３つの手順をすすめています。' in xs, xs[3:6])
            if label != '平文':
                check(f'0 {label}: 表は1行ずつ', all(k in xs for k in ('記録すること、記入例。', '家を出た時刻、6時40分。', '歩いた時間、20分くらい。')), xs)
                check(f'0 {label}: 入れ子の箇条書きも1項目ずつ', '平日だけ。' in xs and '休日は平気。' in xs, xs)
            else:
                check('0 平文: 行の途中の「•」と行末に残った番号を直す', all(k in xs for k in ('Ａさん、天気を見たほうが良さそう。', 'Ｂさん、起きる時刻を見たほうが良さそう。', '朝は深く眠っていることが多い。', '夜は眠りが浅くなりやすい。', '4、終わったら記録する。')), xs)
                check('0 平文: 記号なしの見出しを見つける', by.get('はて？自分は何に困っているのか？', {}).get('ty') == 'heading' and by.get('「５分だけ歩く」の中身を調べる。', {}).get('ty') == 'heading', xs)
            check(f'0 {label}: 行をまたいで文をつなげない（どの区切りも元の1行の中）', not any(('。' in x[:-1]) and ('ワーク1' in x and 'さて' in x) for x in xs))
        r = segs_of(pg, SAMPLE)
        check('0 これまでの見本ノートも読める（見出し・表・引用）', len(r) >= 8 and r[0]['ty'] == 'heading', [e['x'] for e in r][:4])

        # 0c) v69: Webのコピー（Dラボの記事と同じ形）。枠線の無い表・記号の無い箇条書き・記号の読み
        r = segs_of(pg, rd('patterns_mcp.txt'))
        xs = [e['x'] for e in r]
        by = {e['x']: e for e in r}
        g = lambda s: by.get(s, {}).get('g')
        check('0c 表の1行目（列の名前がくっついた行）は読まない', not any(('予定と実際' in x) or x.startswith('項目記録') for x in xs), xs)
        check('0c 表の1行分のマスは1つずつ区切り、言葉の選択肢の「／」は「または」', all(k in xs for k in ('7時に歩く予定が、8時になった。', '動画。「あと１本だけ」と考えた。', '最後の１本を先に決める。', '歩いた時間。', '10分、20分、または30分。', '気分。', '良い、普通、または悪い。')), xs)
        check('0c 「左／左」と「右／右」が同じ数の行は組にして読む', '出た時刻は、6時40分。' in xs and '戻った時刻は、7時20分。' in xs and not any('項目例' in x for x in xs), xs)
        check('0c 表のマスの間0.25秒・行の変わり目0.9秒・表の終わり1.2秒', g('歩いた時間。') == 0.25 and g('10分、20分、または30分。') == 0.9 and g('良い、普通、または悪い。') == 1.2 and g('晴れ。') == 1.2, [(x, g(x)) for x in xs[14:26]])
        check('0c 記号の無い箇条書きは見出しにせず、項目の間0.7秒・終わり0.9秒', by.get('実際には何をしていたか？', {}).get('ty') == 'normal' and g('何時ごろ歩くつもりだったか？') == 0.7 and g('次はどうするか？') == 0.9 and g('雨の日は家の中で歩く。') == 0.9, [(x, g(x)) for x in xs[3:8]])
        check('0c 「#2」→第2回・「ワーク2．」の点は間・番号つき見出しは見出しのまま', xs[0].startswith('散歩の記録をつくろう！、第2回、「') and '散歩ワーク2、雨の日の過ごし方を書く。' in xs and by.get('候補1、起床時刻。', {}).get('ty') == 'heading', xs[:4])
        check('0c 時刻・「４／10」・範囲・℃・or・矢印・◎・＝・続くかぎかっこ・【】', all(k in ''.join(xs) for k in ('10点中４', '6時40分、7時', '20から30分', '15度', 'ストレッチ、またはヨガ', '歩いたあと、水を飲むと良い', 'Ａさん、天気', '「短かった」、「長かった」', '①、準備。前の晩に')), xs)
        check('0c 4列以上の短い値の表は、くっついた列の名前を切って値と組にする', all(k in xs for k in ('日付、7月8日。', '出た時刻、6時40分。', '歩いた時間、20分。', '気分、良い。')) and not any('日付出た' in x for x in xs), xs[-8:])
        check('0c 例のかたまりをはさんで割れた文（「たとえば、」…「ぐらいでOK。」）は1行に戻す', any('たとえば、気になること、雨。' in x for x in xs) and any('傘を出す、ぐらいでOK。' in x for x in xs), xs[-4:])
        check('0c くっついた番号の項目「…歩く2.夜組」は次の番号の前で分ける', '1、朝組、朝に歩く。' in xs and '2、夜組、夜に歩く。' in xs, [x for x in xs if '組' in x])
        check('0c くっついた数字の表は「行の名前は、列名が値」で読む', all(k in xs for k in ('歩数は、朝組がプラス1200歩、夜組がプラス800歩。', '体重は、朝組がマイナス1.5キログラム、夜組がマイナス0.5キログラム。', '気分は、朝組がプラス2点、夜組がプラス1点。', '眠気は、朝組がマイナス1点、夜組がプラス0点。')) and not any('指標' in x for x in xs), xs[-8:])
        check('0c 日数の「1日ずつ」は「いちにち」・日付は残す・長いカタカナ語の「・」はつなぐ', any('記録はいちにちずつ書く。' in x for x in xs) and any('どこで困っているのか」、の確認をする。' in x for x in xs) and any('いちにちのなかで分ける。' in x for x in xs) and any('12月1日に始めた。' in x for x in xs) and any('スミスマシンスクワットとPC・スマホを使う。' in x for x in xs), xs[-3:])
        check('0c 半角カンマ「(#1,#2)」は読点', '前回の続きです！(第1回)' in xs, xs[:3])
        # とても長い文だけ、まん中に近い「、」で2つに分ける（「、」ごとには切らない）
        long1 = 'あ' * 70 + '、' + 'い' * 30 + '、' + 'う' * 70 + '。'
        r2 = segs_of(pg, long1)
        check('0c 150字を超える文は、まん中に近い「、」で分ける', [e['x'] for e in r2] == ['あ' * 70 + '、', 'い' * 30 + '、' + 'う' * 70 + '。'], [e['x'] for e in r2])
        r3 = segs_of(pg, 'い' * 60 + '、' + 'ろ' * 60 + '。')
        check('0c 150字までの文は分けない', len(r3) == 1, [e['x'] for e in r3])
        ctx.close()

        # 0b) 実際に作られる音（Android のまとめ再生）で、区切りの間に無音が入っているか
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-migrated-v65': '1'})
        load_and_play(page, text=rd('patterns_plain.txt'), wait_ms=4000)
        m = page.evaluate("""async () => {
          const buf = await (await fetch(tts._continuousUrl)).arrayBuffer();
          const v = new DataView(buf); const sr = v.getUint32(24, true);
          const pcm = new Int16Array(buf, 44);
          const tl = tts._continuousTimeline; const out = [];
          for (let k = 0; k < tl.length; k++) {
            const a = Math.round(tl[k].end * sr);
            const b = k + 1 < tl.length ? Math.round(tl[k+1].start * sr) : pcm.length;
            let silent = true; for (let j = a; j < b; j++) if (pcm[j] !== 0) { silent = false; break; }
            out.push({ i: tl[k].index, heard: +(((b - a) / sr) / tts.rate).toFixed(2), want: tts._gapAfter(tl[k].index), silent });
          }
          return out;
        }""")
        check('0b 音の中の無音が決めた長さどおり（聞こえる長さ）', len(m) >= 5 and all(abs(e['heard'] - e['want']) < 0.02 and e['silent'] for e in m), m)
        check('0b 見出しの前に0.9秒の無音がある', any(e['heard'] >= 0.88 for e in m), m)
        check('0b かたまりの最後にも間がある', m[-1]['heard'] > 0.2, m[-1])
        check('0b 画面のエラーなし', not errors, errors)
        ctx.close()

        # 1) Android・VOICEVOX 正常 → まとめ再生（画面ロック用）で読み、エラーなし
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'GKEY', 'obs-tts-migrated-v65': '1'})
        load_and_play(page, wait_ms=5000)
        lg = logs(page)
        check('1 Android+VOICEVOX: まとめ再生が始まる', any('continuous playing' in l for l in lg), lg[-5:])
        check('1 VOICEVOX だけが呼ばれる', calls and all(c[0] == 'voicevox' for c in calls), calls[:5])
        check('1 画面のエラーなし', not errors, errors)
        ctx.close()

        # 2) VOICEVOX 上限 → Google（Chirp 3 HD）へ自動切替・お休み中の表示
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'GKEY', 'obs-tts-migrated-v65': '1'}, vv='points')
        load_and_play(page, wait_ms=5000)
        lg = logs(page)
        g = [c for c in calls if c[0] == 'google']
        check('2 上限で Google に切り替わる', g and g[0][1] == 'ja-JP-Chirp3-HD-Aoede', calls[:6])
        check('2 VOICEVOX は1回で諦める（何度も叩かない）', len([c for c in calls if c[0] == 'voicevox']) == 1, [c for c in calls if c[0] == 'voicevox'])
        check('2 お休み中の帯が出る', page.evaluate("document.getElementById('voicevox-fallback-banner').classList.contains('show')"))
        check('2 再生は続いている', page.evaluate('tts.isPlaying') or any('continuous ended' in l for l in lg), lg[-5:])
        check('2 Google の文字数が数えられる', page.evaluate("Object.values(JSON.parse(localStorage.getItem('obs-tts-google-tts-char-usage')||'{}'))[0] > 0"))
        check('2 画面のエラーなし', not errors, errors)
        # 再読み込みしてもお休みが続く（毎回 VOICEVOX を叩かない）
        page.reload(); page.wait_for_timeout(500)
        calls.clear()
        load_and_play(page, wait_ms=3000)
        check('2 再読込後もお休みが続く', not [c for c in calls if c[0] == 'voicevox'] and [c for c in calls if c[0] == 'google'], calls[:4])
        ctx.close()

        # 3) VOICEVOX が落ちていて Google のキーも不正 → 本体の声で続ける（止まらない）
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'BAD', 'obs-tts-migrated-v65': '1'}, vv='down', google='badkey')
        load_and_play(page, wait_ms=6000)
        lg = logs(page)
        check('3 全部だめなら本体の声へ', any('device voice fallback' in l for l in lg), lg[-6:])
        vvc = [c for c in calls if c[0] == 'voicevox']
        check('3 VOICEVOX を叩くのは数回で止まる（お休みに入る）', 1 <= len(vvc) <= 8, len(vvc))
        check('3 画面のエラーなし', not errors, errors)
        ctx.close()

        # 3b) 本体の声のあいだに声を選び直す → 本体の声を止めてクラウドで読み直す。一時停止で本体の声も止まる
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'GKEY2', 'obs-tts-migrated-v65': '1'}, vv='down', google='badkey')
        page.evaluate("window.__cancels = 0; const c = speechSynthesis.cancel.bind(speechSynthesis); speechSynthesis.cancel = () => { window.__cancels++; c(); }; speechSynthesis.speak = u => { window.__spoken = (window.__spoken || 0) + 1; }")
        load_and_play(page, text=chr(10).join(['一つ目。','二つ目。','三つ目。','四つ目。','五つ目。','六つ目。','七つ目。']), wait_ms=5000)
        on_device = page.evaluate('tts._deviceFallback')
        page._mode['google'] = 'ok'
        calls.clear()
        page.evaluate("document.getElementById('google-tts-key').value = 'GKEY3'; document.getElementById('btn-save-settings').click()")
        page.wait_for_timeout(3000)
        st = page.evaluate("({dev: tts._deviceFallback, cancels: window.__cancels})")
        lg = logs(page)
        after = lg[[i for i, l in enumerate(lg) if '声: 本体の声' in l][-1]:]
        check('3b 本体の声→設定を直すとクラウドで読み直す', on_device and not st['dev'] and [c for c in calls if c[0] == 'google'] and any('continuous playing' in l for l in after), (on_device, st, after))
        page.evaluate("loadText('一つ目。'); tts.isPlaying = true; tts._deviceFallback = true")
        before = page.evaluate('window.__cancels')
        page.click('#btn-play')  # 一時停止
        check('3b 一時停止で本体の声も止める', page.evaluate('window.__cancels') > before and not page.evaluate('tts.isPlaying'))
        check('3b 画面のエラーなし', not errors, errors)
        ctx.close()

        # 4) Chirp 3 HD が使えないキー → Neural2 で読み続ける
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'google', 'obs-tts-google-tts-key': 'GKEY', 'obs-tts-google-tts-voice': 'ja-JP-Chirp3-HD-Aoede', 'obs-tts-migrated-v64': '1'}, google='nochirp')
        load_and_play(page, wait_ms=5000)
        names = [c[1] for c in calls if c[0] == 'google']
        check('4 Chirp がだめなら Neural2 へ', names[:2] == ['ja-JP-Chirp3-HD-Aoede', 'ja-JP-Neural2-B'], names[:4])
        check('4 2文目からは最初から Neural2', names[2:] and all('Neural2' in n for n in names[2:]), names[:6])
        check('4 画面のエラーなし', not errors, errors)
        ctx.close()

        # 5) 前の版の設定を引き継ぐ（プレイヤーで Google Neural2-C を選んでいた人）
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-engine': 'google-tts', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'GKEY', 'obs-tts-google-tts-voice': 'ja-JP-Neural2-C', 'obs-tts-voicevox-speaker': '8', 'obs-tts-voicevox-failed-at': str(int(time.time() * 1000))})
        st = page.evaluate("({p: localStorage.getItem('obs-tts-provider'), v: localStorage.getItem('obs-tts-google-tts-voice'), sel: document.getElementById('player-cloud-voice').value, spk: document.getElementById('voicevox-speaker-select').value, cd: tts.cooldownRemainingMs('voicevox'), vvkey: document.getElementById('voicevox-key').value})")
        check('5 Google を選んでいた設定を引き継ぐ', st['p'] == 'google' and st['v'] == 'ja-JP-Chirp3-HD-Charon' and st['sel'] == 'google:ja-JP-Chirp3-HD-Charon', st)
        check('5 キー・キャラ・上限中の情報も引き継ぐ', st['spk'] == '8' and st['vvkey'] == 'VVKEY' and st['cd'] > 100 * 60e3, st)
        check('5 画面のエラーなし', not errors, errors)
        ctx.close()

        # 5b) v65: Google のキーがある人は、いつも使う声が Google になる（キーが無い人は VOICEVOX のまま）
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-google-tts-key': 'GKEY', 'obs-tts-migrated-v64': '1'})
        load_and_play(page, wait_ms=3000)
        st = page.evaluate("({p: localStorage.getItem('obs-tts-provider'), chain: tts._providerChain().join(',')})")
        body = [c for c in calls if c[0] == 'google']
        check('5b Google のキーがある人は Google が先になる', st['p'] == 'google' and st['chain'] == 'google,voicevox' and body and not [c for c in calls if c[0] == 'voicevox'], (st, calls[:3]))
        check('5b 画面のエラーなし', not errors, errors)
        ctx.close()
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY', 'obs-tts-migrated-v64': '1'})
        check('5b Google のキーが無い人は VOICEVOX のまま', page.evaluate("localStorage.getItem('obs-tts-provider')") == 'voicevox')
        ctx.close()

        # 6) PC（Android 以外）・VOICEVOX 正常 → 1文ずつ再生で最後まで読む
        ctx, page, calls, errors = make_page(browser, PC_UA, {'obs-tts-provider': 'voicevox', 'obs-tts-voicevox-key': 'VVKEY'})
        load_and_play(page, text='一つ目の文です。二つ目の文です。\n\n三つ目の文です。', wait_ms=4000)
        lg = logs(page)
        check('6 PC: 最後まで読み終わる', not page.evaluate('tts.isPlaying') and page.evaluate("document.getElementById('toast').textContent").startswith('読み上げ完了'), (page.evaluate("document.getElementById('toast').textContent"), lg[-4:]))
        check('6 画面のエラーなし', not errors, errors)
        st = page.evaluate("({r: tts.rate, s: document.getElementById('speed-slider').value, d: document.getElementById('speed-display').textContent})")
        check('6 最初の速さは1.6倍', st == {'r': 1.6, 's': '16', 'd': '1.6x'}, st)
        ctx.close()

        # 7) Gemini を選んで上限 → VOICEVOX に回る（新しいモデル名で呼ぶ）
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {'obs-tts-provider': 'gemini', 'obs-tts-cloud-key': 'GEM', 'obs-tts-voicevox-key': 'VVKEY'}, gemini='quota')
        load_and_play(page, wait_ms=4000)
        gm = [c for c in calls if c[0] == 'gemini']
        check('7 Gemini は新しいモデル名で呼ぶ', gm and gm[0][1] == 'gemini-3.8-flash-tts', gm[:2])
        check('7 Gemini 上限 → VOICEVOX に回る', [c for c in calls if c[0] == 'voicevox'] and len(gm) == 1, calls[:5])
        check('7 画面のエラーなし', not errors, errors)
        ctx.close()

        # 8) 設定画面: キーのテスト・保存
        ctx, page, calls, errors = make_page(browser, ANDROID_UA, {}, google='nochirp')
        page.click('.tab[data-tab="settings"]')
        page.fill('#voicevox-key', 'VVKEY'); page.fill('#google-tts-key', 'GKEY')
        page.click('#btn-test-key'); page.wait_for_timeout(1500)
        res = page.inner_text('#key-test-result')
        check('8 キーのテスト結果が全部出る', 'VOICEVOX: 使えます' in res and 'Google: 使えます' in res and 'Neural2' in res and '今の読む順番: Google → VOICEVOX → 本体の声' in res, res)
        page.select_option('#tts-provider-select', 'google')
        page.click('#btn-save-settings'); page.wait_for_timeout(300)
        st = page.evaluate("({p: localStorage.getItem('obs-tts-provider'), k: localStorage.getItem('obs-tts-google-tts-key'), chain: tts._providerChain().join(','), opts: document.getElementById('player-cloud-voice').options.length})")
        check('8 保存すると順番が Google → VOICEVOX になる', st['p'] == 'google' and st['k'] == 'GKEY' and st['chain'] == 'google,voicevox' and st['opts'] == 22, st)
        page.screenshot(path=os.path.join(OLD_DIR, 'settings.png'), full_page=False)
        check('8 画面のエラーなし', not errors, errors)
        ctx.close()

        browser.close()
    srv.shutdown()
    bad = [r for r in results if not r[1]]
    print(f'\n{len(results) - len(bad)}/{len(results)} passed')
    sys.exit(1 if bad else 0)

main()
