#!/usr/bin/env python3

# @raycast.schemaVersion 1
# @raycast.title Journal to Log
# @raycast.mode fullOutput
# @raycast.packageName Journal
# @raycast.icon 🤖
# @raycast.description journal.bike の完了タスクと作業ログを log.bike へ移動する

"""journal.bike の完了タスクと作業ログを log.bike へ移動する。

使い方: journal-to-log.py [--dry-run] [--dir フォルダ]
  完了タスク: トップレベルにあり data-type="task" と data-done を持つ行を、子ごと
              log.bike の Done > 実行日の下へ移す。
  作業ログ  : トップレベルの YYYY-MM-DD 行のうち実行日より前のものを、log.bike の
              Log の下へ移す。同じ日付の行があれば中身をその末尾に合流させる。
  初回のみ  : journal.bike の「Done」の下に溜まった日付行も、元の日付のまま移す。
              backup/before-migration.journal.bike があれば移行済みとみなす。
終了コード: 0=正常（変更なしを含む） 1=中止（ファイルは元のまま）
"""
import argparse
import datetime as dt
import glob
import os
import random
import re
import string
import subprocess
import sys
import xml.etree.ElementTree as E
from collections import Counter

JOURNAL_DIR = '~/Library/CloudStorage/Box-Box/Journal'
KEEP_BACKUPS = 10
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'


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


def key(li):
    return (E.tostring(li.find('p'), encoding='unicode').strip(),
            li.get('data-type'), li.get('data-done'))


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
    # 本文や属性の > は &gt; になるため、' />' は空要素の末尾にしか現れない
    body = E.tostring(root, encoding='unicode').replace(' />', '/>')
    return (HEAD + body + '\n').encode('utf-8')


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def load(path):
    raw = read(path)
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
    row = E.Element('li', {'id': new_id(used)})
    E.SubElement(row, 'p').text = day.isoformat()
    pos = next((i for i, (d, _) in enumerate(rows) if d and d < day), len(rows))
    ul.insert(pos, row)
    return row


def add(li, row, used):
    for n in li.iter('li'):           # log.bike と重複する ID だけ振り直す
        if n.get('id') in used:
            n.set('id', new_id(used))
        else:
            used.add(n.get('id'))
    child_ul(row).append(li)


def contents(*tops):
    """日付行以外の全行（文字・リンク・完了日時）。移動前後の照合に使う"""
    return Counter(key(li) for top in tops for li in top.iter('li') if as_date(li) is None)


def write(path, data):
    with open(path, 'r+b') as f:
        f.write(data)
        f.truncate()
        f.flush()
        os.fsync(f.fileno())
    if read(path) != data:
        raise OSError(f'{path} の書き込み結果が一致しません')


def check_bike():
    """対象ファイルを Bike で開いていたら中止する（未保存の編集との衝突を防ぐ）"""
    if sys.platform != 'darwin':
        return
    if subprocess.run(['/usr/bin/pgrep', '-x', 'Bike'], stdout=subprocess.DEVNULL).returncode != 0:
        return
    try:
        r = subprocess.run(
            ['/usr/bin/osascript',
             '-e', "set AppleScript's text item delimiters to linefeed",
             '-e', 'tell application "Bike" to set docNames to name of every document',
             '-e', 'return docNames as text'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8', timeout=60)
    except subprocess.TimeoutExpired:
        r = None
    if r is None or r.returncode != 0:
        raise Stop('Bike で開いているファイルを確認できません。Bike を終了してから実行してください'
                   + (f'\n{r.stderr.strip()}' if r else ''))
    names = {n.strip() for n in r.stdout.splitlines()}
    opened = [n for n in ('journal', 'log') if names & {n, n + '.bike'}]
    if opened:
        raise Stop('Bike で開いています: ' + '、'.join(n + '.bike' for n in opened)
                   + '\n保存して閉じてから、もう一度実行してください')


def main():
    ap = argparse.ArgumentParser(description='journal.bike の完了タスクと作業ログを log.bike へ移動する')
    ap.add_argument('--dir', default=JOURNAL_DIR, help='journal.bike と log.bike のあるフォルダ')
    ap.add_argument('--dry-run', action='store_true', help='書き換えずに移動対象だけ表示する')
    a = ap.parse_args()
    base = os.path.expanduser(a.dir)
    now = dt.datetime.now()
    today = now.date()
    jp, lp = (os.path.join(base, n) for n in ('journal.bike', 'log.bike'))
    bdir = os.path.join(base, '.autolog', 'backup')
    migrate = not os.path.exists(os.path.join(bdir, 'before-migration.journal.bike'))

    if not a.dry_run:
        check_bike()
    jraw, jroot, jtop = load(jp)
    lraw, lroot, ltop = load(lp)
    before = contents(jtop, ltop)
    used = {e.get('id') for t in ('li', 'ul') for e in lroot.iter(t) if e.get('id')}
    done, log = section(ltop, 'Done'), section(ltop, 'Log')
    report, removed = [], Counter()

    def move_day(li, parent, sec, day):
        items = kids(li)
        row = date_row(sec, day, used)
        for k in items:
            add(k, row, used)
        parent.remove(li)
        return len(items)

    if migrate:
        for box in [x for x in jtop.findall('li') if text(x) == 'Done']:
            for li in kids(box):
                day = as_date(li)
                if day is None:
                    continue
                sec = done if any(is_done(k) for k in kids(li)) else log
                n = move_day(li, box.find('ul'), sec, day)
                report.append(f'既存の Done → {text(sec)}: {day}（{n}件）')
            if not kids(box):
                removed[key(box)] += 1
                jtop.remove(box)

    for li in [x for x in jtop.findall('li') if is_done(x)]:
        left = sum(1 for n in li.iter('li')
                   if n.get('data-type') == 'task' and not n.get('data-done'))
        report.append(f'完了タスク: {text(li)}' + (f' ※未完了の子タスク{left}件を含む' if left else ''))
        jtop.remove(li)
        add(li, date_row(done, today, used), used)

    for li in jtop.findall('li'):
        day = as_date(li)
        if day and day < today:
            n = move_day(li, jtop, log, day)
            report.append(f'作業ログ: {day}（{n}件）')

    if not report:
        print('移動する項目はありません')
        return

    if contents(jtop, ltop) + removed != before:
        raise Stop('移動前後で内容が一致しません')
    if not jtop.findall('li'):
        raise Stop('journal.bike が空になります')
    indent(jtop, 2)
    indent(ltop, 2)
    jnew, lnew = dump(jroot), dump(lroot)
    for raw in (jnew, lnew):
        ids = [e.get('id') for e in E.fromstring(raw).iter('li')]
        if len(ids) != len(set(ids)):
            raise Stop('ID が重複しています')

    lines = f'（{today}）: {len(report)}件\n' + '\n'.join('- ' + r for r in report)
    if a.dry_run:
        print('試算' + lines)
        return

    os.makedirs(bdir, exist_ok=True)
    stamp = 'before-migration' if migrate else now.strftime('%Y%m%d-%H%M%S')
    for name, raw in (('journal', jraw), ('log', lraw)):
        with open(os.path.join(bdir, f'{stamp}.{name}.bike'), 'wb') as f:
            f.write(raw)
    if read(jp) != jraw or read(lp) != lraw:
        raise Stop('処理中にファイルが更新されました。もう一度実行してください')
    try:
        write(lp, lnew)
        write(jp, jnew)
    except Exception:
        write(lp, lraw)
        write(jp, jraw)
        raise
    print('移動' + lines)
    for name in ('journal', 'log'):   # 古いバックアップを消す（初回移行前の分は残す）
        for p in sorted(glob.glob(os.path.join(bdir, f'[0-9]*.{name}.bike')))[:-KEEP_BACKUPS]:
            try:
                os.remove(p)
            except OSError:
                pass


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print(f'中止: {e}')
        sys.exit(1)
