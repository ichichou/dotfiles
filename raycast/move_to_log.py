#!/usr/bin/env python3
"""journal.bike の完了タスクと作業ログを log.bike へ移動する。

使い方: python3 move_to_log.py [--dir フォルダ] [--dry-run]
  完了タスク: トップレベルにあり data-type="task" と data-done を持つ行を、子ごと
              log.bike の Done > 実行日（日本時間）の下へ移す。
  作業ログ  : トップレベルの YYYY-MM-DD 行のうち実行日より前のものを、log.bike の
              Log の下へ移す。同じ日付の行があれば中身をその末尾に合流させる。
  初回のみ  : journal.bike の「Done」の下に溜まった日付行も、元の日付のまま移す。
              backup/journal.before-migration.bike があれば移行済みとみなす。
終了コード: 0=正常（変更なしを含む） 1=エラー（未変更または復元済み）
            3=ファイルが編集中の可能性があるため見送り
"""
import argparse, datetime as dt, hashlib, os, random, re, string, sys, time
from collections import Counter
from lxml import etree as E

JST = dt.timezone(dt.timedelta(hours=9))
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
HEAD = b'<?xml version="1.0" encoding="UTF-8"?>\n'
QUIET_SECONDS = 300


class Stop(Exception):
    pass


def text(li):
    return ''.join(li.find('p').itertext()).strip()


def kids(li):
    return li.findall('ul/li')


def as_date(li):
    """日付行なら date、そうでなければ None"""
    s = text(li)
    if li.get('data-type') or not DATE.fullmatch(s):
        return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def is_done(li):
    return li.get('data-type') == 'task' and bool(li.get('data-done'))


def indent(ul, level):
    """Bike と同じ字下げに整える（p の中には触れない）"""
    pad = '\n' + '  ' * level
    items = ul.findall('li')
    ul.text = pad + '  '
    for i, li in enumerate(items):
        li.text = pad + '    '
        li.tail = pad if i == len(items) - 1 else pad + '  '
        sub = li.find('ul')
        li.find('p').tail = pad + '  ' if sub is None else pad + '    '
        if sub is not None:
            sub.tail = pad + '  '
            indent(sub, level + 2)


def dump(root):
    return HEAD + E.tostring(root, encoding='UTF-8') + b'\n'


def load(path):
    raw = open(path, 'rb').read()
    root = E.fromstring(raw)
    top = root.find('body/ul')
    if top is None:
        raise Stop(f'{os.path.basename(path)}: 想定した構造ではありません')
    indent(top, 2)
    if dump(root) != raw:
        raise Stop(f'{os.path.basename(path)}: 書式が想定と異なり、元どおりに書き戻せません')
    return raw, root, top


def section(top, name):
    found = [li for li in top.findall('li') if text(li) == name]
    if len(found) != 1:
        raise Stop(f'log.bike のトップレベルに「{name}」が{len(found)}個あります（1個のはず）')
    return found[0]


def new_id(used):
    while True:
        s = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
        if s not in used:
            used.add(s)
            return s


def child_ul(li):
    ul = li.find('ul')
    return E.SubElement(li, 'ul') if ul is None else ul


def date_row(sec, day, used):
    """sec の下の day の行を返す。なければ降順の位置に作る"""
    ul = child_ul(sec)
    rows = [(as_date(li), li) for li in ul.findall('li')]
    for d, li in rows:
        if d == day:
            return li
    row = E.Element('li', id=new_id(used))
    E.SubElement(row, 'p').text = day.isoformat()
    for d, li in rows:
        if d and d < day:
            li.addprevious(row)
            return row
    ul.append(row)
    return row


def move(li, row, used):
    for n in li.iter('li'):           # log.bike と重複する ID だけ振り直す
        if n.get('id') in used:
            n.set('id', new_id(used))
        else:
            used.add(n.get('id'))
    old = li.getparent()
    child_ul(row).append(li)
    if not old.findall('li') and old.getparent().tag == 'li':
        old.getparent().remove(old)


def contents(*tops):
    """日付行以外の全行（文字・リンク・完了日時）。移動前後の照合に使う"""
    c = Counter()
    for top in tops:
        for li in top.iter('li'):
            if as_date(li) is None:
                p = E.fromstring(E.tostring(li.find('p'), with_tail=False))
                c[(E.tostring(p), li.get('data-type'), li.get('data-done'))] += 1
    return c


def write(path, data):
    with open(path, 'r+b') as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())
    if open(path, 'rb').read() != data:
        raise OSError(f'{path} の書き込み結果が一致しません')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    now = dt.datetime.now(JST)
    today = now.date()
    bdir = os.path.join(a.dir, '.autolog', 'backup')
    migrate = not os.path.exists(os.path.join(bdir, 'journal.before-migration.bike'))
    jp, lp = (os.path.join(a.dir, n) for n in ('journal.bike', 'log.bike'))

    if not a.dry_run:
        for p in (jp, lp):
            if time.time() - os.path.getmtime(p) < QUIET_SECONDS:
                print(f'見送り: {os.path.basename(p)} が5分以内に更新されています')
                return 3

    jraw, jroot, jtop = load(jp)
    lraw, lroot, ltop = load(lp)
    before = contents(jtop, ltop)
    used = {e.get('id') for e in lroot.iter('li', 'ul') if e.get('id')}
    done, log = section(ltop, 'Done'), section(ltop, 'Log')
    report, removed = [], Counter()

    def move_day(li, sec, day):
        n = len(kids(li))
        row = date_row(sec, day, used)
        for k in kids(li):
            move(k, row, used)
        li.getparent().remove(li)
        return n

    if migrate:
        for box in [x for x in jtop.findall('li') if text(x) == 'Done']:
            for li in kids(box):
                day = as_date(li)
                if day is None:
                    continue
                sec = done if any(is_done(k) for k in kids(li)) else log
                n = move_day(li, sec, day)
                report.append(f'既存の Done → {text(sec)}: {day}（{n}件）')
            if not kids(box):
                removed[(E.tostring(E.fromstring(E.tostring(box.find("p"), with_tail=False))),
                         box.get('data-type'), box.get('data-done'))] += 1
                jtop.remove(box)

    tasks = [li for li in jtop.findall('li') if is_done(li)]
    for li in tasks:
        left = sum(1 for n in li.iterdescendants('li')
                   if n.get('data-type') == 'task' and not n.get('data-done'))
        report.append(f'完了タスク: {text(li)}' + (f' ※未完了の子タスク{left}件を含む' if left else ''))
        move(li, date_row(done, today, used), used)

    for li in jtop.findall('li'):
        day = as_date(li)
        if day and day < today:
            n = move_day(li, log, day)
            report.append(f'作業ログ: {day}（{n}件）')

    if not report:
        print('移動する項目はありません')
        return 0

    if contents(jtop, ltop) + removed != before:
        raise Stop('移動前後で内容が一致しません')
    if not jtop.findall('li'):
        raise Stop('journal.bike が空になります')
    indent(jtop, 2)
    indent(ltop, 2)
    jnew, lnew = dump(jroot), dump(lroot)
    for r in (E.fromstring(jnew), E.fromstring(lnew)):
        ids = [e.get('id') for e in r.iter('li')]
        if len(ids) != len(set(ids)):
            raise Stop('ID が重複しています')

    print(f'{"試算" if a.dry_run else "移動"}（{today}）: {len(report)}件')
    print('\n'.join('- ' + r for r in report))
    if a.dry_run:
        return 0

    # バックアップは曜日ごとに上書き（7世代）。初回移行分は別名で残す
    os.makedirs(bdir, exist_ok=True)
    slot = 'before-migration' if migrate else now.strftime('%u-%a')
    for name, raw in (('journal', jraw), ('log', lraw)):
        with open(os.path.join(bdir, f'{name}.{slot}.bike'), 'wb') as f:
            f.write(raw)
    if open(jp, 'rb').read() != jraw or open(lp, 'rb').read() != lraw:
        print('見送り: 処理中にファイルが更新されました')
        return 3
    try:
        write(lp, lnew)
        write(jp, jnew)
    except Exception:
        write(lp, lraw)
        write(jp, jraw)
        raise
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:
        print(f'エラー: {e}')
        sys.exit(1)
