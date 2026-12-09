#!/bin/bash
# 装一个 launchd 任务：每 30 分钟跑一次看门狗（tools/watch_quiz.py），
# 发现「题的欠账还在、但上轮已经超过 3 小时没动静」就手动 dispatch 一次出题。
#
# 为什么不用 crontab：macOS 上 crontab 在睡眠唤醒后不会补跑，launchd 的 StartInterval
# 会在唤醒后接着算，而且能随用户登录自动加载。
#
# 用法：bash tools/install_watchdog.sh          安装并立即加载
#       bash tools/install_watchdog.sh --remove 卸载
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="cn.jiaosen.vocabcross.watch"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOGDIR="$HOME/.vocabcross"

if [ "${1:-}" = "--remove" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "已卸载 $LABEL"
  exit 0
fi

mkdir -p "$HOME/Library/LaunchAgents" "$LOGDIR"

cat > "$PLIST" <<PLIST_END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>$REPO_DIR/tools/watch_quiz.py</string>
  </array>
  <key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOGDIR/launchd.out</string>
  <key>StandardErrorPath</key><string>$LOGDIR/launchd.err</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
</dict>
</plist>
PLIST_END

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
launchctl kickstart -k "gui/$(id -u)/$LABEL"

echo "已安装：$PLIST"
echo "看日志：tail -f $LOGDIR/watch.log"
echo "密钥：把 fine-grained PAT 写进 $LOGDIR/pat 并 chmod 600（只给本仓库 Actions: write）"
