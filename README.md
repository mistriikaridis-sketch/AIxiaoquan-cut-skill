# 短视频剪辑与质检 Skill

用于把真人口播素材交付为带字幕、图解和同名真人封面的成片，也可单独复核过去的批次。

将 `short-video-editing` 文件夹放入 Codex 的用户技能目录（通常为 `~/.codex/skills`），在对话中调用 `$short-video-editing`。

~~~text
$short-video-editing 按参考样片剪这批素材，使用 1.2 倍速和大号无描边字幕。交付成片、真人封面和分镜，并汇报重复与音频异常。
~~~

- [技能入口](SKILL.md)
- [制作、运行与交付说明](references/production.md)
- [FFmpeg 渲染脚本](scripts/render.py)
- [批次质检脚本](scripts/audit.py)

脚本依赖 Python 3.11+、FFmpeg 和 FFprobe。转写、口播匹配、图卡和封面设计由使用技能的助手结合可用工具完成。
