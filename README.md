# My GKD Subscription

个人维护的 GKD 订阅。订阅 ID 固定为 `957134`。本项目不再聚合任何第三方上游规则，也不再设置每日自动更新任务。

## 订阅地址

主订阅：

```
https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.json5
```

版本检查：

```
https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.version.json5
```

订阅 ID、主订阅地址和版本检查地址保持不变。

## 规则来源

- `source/base-gkd.json5`：迁移时冻结的现有主订阅完整规则基线。
- `custom/gkd.json5`：由「规则添加」APP 上传并经用户确认的新规则。
- `archive/`：迁移前的 APP 上传源及管理配置归档，不参与构建。
- `management/`：APP 规则管理功能使用的当前配置。

现有主订阅规则以冻结基线为准。APP 上传源已单独归档并清空待上传队列；迁移前上传的规则已逐项核对，均已在原正式订阅中体现。后续 APP 上传继续使用原来的 `custom/gkd.json5` 路径。

## 构建方式

订阅构建使用 GKD 官方 `@gkd-kit/define` 与 `@gkd-kit/tools`：

1. 将冻结基线与 APP 新上传规则及管理配置处理为完整规则数据。
2. 生成官方模板结构：`src/subscription.ts`、`src/categories.ts`、`src/globalGroups.ts` 和 `src/apps/` 下的分应用文件。
3. 执行官方 `checkSubscription()`、`checkApiVersion()` 和 `updateDist()`。
4. 校验通过后更新 `dist/gkd.json5` 与 `dist/gkd.version.json5`。

GitHub Actions 只在主分支提交、手动运行或 PR 检查时执行；没有定时任务，也不会下载外部规则源。构建完成后，APP 可通过公开版本文件确认本次订阅是否真正更新。

## 本地开发

需要 Node.js 26、pnpm 11 和 Python 3.12：

```bash
pip install json5
pnpm install
python -m unittest discover -s tests -v
python merge_gkd.py
python validate_gkd.py
python scripts/prepare_official_sources.py
pnpm run check
pnpm run build
```
