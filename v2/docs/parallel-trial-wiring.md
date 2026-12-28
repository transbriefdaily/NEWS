# TransBrief v2 正式三天平行試跑接線說明

範本：`v2/templates/github-actions-parallel-trial.yml`

- 只能手動觸發，沒有 schedule。GitHub schedule 只從預設分支（main）的
  workflow 檔觸發；試跑期不把排程放進 main，避免未驗證系統自動跑。
- permissions 只有 `contents: read`：不部署、不改正式新聞、不發布社群。
- 產出只有 artifact：試跑紀錄、驗證結果、社群／電子報／短片草稿。
- 九版全過才申請正式切換；任一失敗重新計三天；模擬不計入。
- 完整接線清單見工作區文件
  `2026-12-25-TransBrief正式三天平行試跑接線清單.md`。
