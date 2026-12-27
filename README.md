# 实时热点新闻看板 · 数据生成

个人学习项目，按现状提供，不承诺维护。

每 30 分钟由 GitHub Actions 抓取公开信源（Google News 中文版、Hacker News、Polymarket、Google Trends），英文标题机器翻译为简体中文，生成 `news.json` 发布到 `data` 分支（单提交覆盖，不累积历史）。供博客页面 https://m8899.dpdns.org/html/news-board.html 读取。

数据为公开信源聚合与机器翻译，仅供学习参考，不构成任何建议；与各信源无隶属关系。使用者应遵守各信源条款与速率限制。
