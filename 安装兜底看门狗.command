#!/bin/bash
# 双击我，装一次就好。
# 作用：让这台 Mac 每 30 分钟看一眼「题库还欠着吗、该跑没跑」，需要时替你手动触发一次。
# 卸载：把本文件拖到终端，后面加 --remove，即
#       bash "/path/to/安装兜底看门狗.command" --remove
cd "$(dirname "$0")" || exit 1

echo "观词渡 · 兜底看门狗"
echo "----------------------------------------"
if [ ! -f "$HOME/.vocabcross/pat" ]; then
  echo "还差一步：需要一个 GitHub 令牌才能替你触发。"
  echo
  echo "1) 打开 https://github.com/settings/personal-access-tokens/new"
  echo "2) Token name 随便填（比如 vocabcross-watch），Expiration 选 90 天或 No expiration"
  echo "3) Repository access 选 Only select repositories → 只勾 Johns18104/VocabCross"
  echo "4) Permissions → Repository permissions → 找到 Actions，改成 Read and write"
  echo "5) 生成后复制那串 github_pat_...，粘到下面（输入时不显示）"
  echo
  printf "粘贴令牌后回车："
  IFS= read -rs TOKEN
  echo
  if [ -z "$TOKEN" ]; then
    echo "没收到令牌，什么都没做。下次再双击我。"
    exit 1
  fi
  mkdir -p "$HOME/.vocabcross"
  printf '%s' "$TOKEN" > "$HOME/.vocabcross/pat"
  chmod 600 "$HOME/.vocabcross/pat"
  echo "已保存到 ~/.vocabcross/pat（权限 600）"
  echo
fi

bash tools/install_watchdog.sh
STATUS=$?
echo "----------------------------------------"
if [ $STATUS -eq 0 ]; then
  echo "装好了。它会每 30 分钟自查一次，日志在 ~/.vocabcross/watch.log"
  echo "这个窗口可以直接关掉。"
else
  echo "没装成。把上面的报错发我，我看看是不是系统限制。"
fi
