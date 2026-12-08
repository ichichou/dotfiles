#!/usr/bin/osascript
# @raycast.schemaVersion 1
# @raycast.title Ghostty Here
# @raycast.mode silent
# @raycast.icon 👻

-- Finder の最前面ウィンドウのフォルダを取得（取れなければダウンロードフォルダ）
set dir to POSIX path of (path to downloads folder)
tell application "Finder"
  try
    if (count of Finder windows) > 0 then
      set dir to POSIX path of (target of front Finder window as alias)
    end if
  end try
end tell

-- Ghostty が起動していなければ、そのフォルダで新規ウィンドウを開いて終了
if application "Ghostty" is not running then
  do shell script "open -a Ghostty " & quoted form of dir
  return
end if

-- 起動中なら最前面のウィンドウに新規タブを追加（ウィンドウがなければ新規ウィンドウ）
tell application "Ghostty"
  set cfg to new surface configuration
  set initial working directory of cfg to dir
  if (count of windows) > 0 then
    new tab in front window with configuration cfg
  else
    new window with configuration cfg
  end if
  activate
end tell
