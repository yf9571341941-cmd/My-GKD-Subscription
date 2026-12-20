# My GKD Subscription

个人维护的 GKD 多源整合订阅。当前订阅 ID 为 `957134`，版本号恢复为 UTC 日期时间戳格式，GKD 列表按日期显示（例如 `v20261206`）。GitHub Actions 每天自动拉取上游规则、合并去重，并使用 GKD 官方选择器解析器检查语法和属性类型；通过校验后生成订阅文件。

## 订阅地址

主订阅：

```
https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.json5
```

版本检查文件（主订阅使用）：

```
https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.version.json5
```

## 当前上游来源

- Lin-arm/GKD_subscription
- VolcanoSAhrimp/gkd-rule
- mrlctate/gkd-mrlc
- MengNianxiaoyao/gkd-subscription
- yanmuq/muqi_gkd
- Lin-arm/gkd-Rules
- 用户指定的主订阅源：`yf9571341941-cmd/-/gkdCollection.json5`
- 用户自定义快照规则：`custom/gkd.json5`（独立维护，自动参与合并）

主订阅源优先；用户自定义快照规则独立维护并参与合并；其他来源仅补充未包含的规则。合并时保留不同执行条件、动作和独立开关语义，不因选择器相同或名称相似而强行合并。

订阅 ID 固定为 `957134`，与此前版本保持一致。当前仅保留原主订阅地址，不配置备用 CDN 地址。\n\n## 自动更新与校验

GitHub Actions 每日自动更新，也可在仓库 Actions 页面手动运行 **Update GKD subscription**。主分支的规则合并或校验程序变更也会触发构建。

每次构建使用 `@gkd-kit/selector` 官方解析器检查 `matches`、`anyMatches`、`excludeMatches` 等选择器。无法安全修复的非法规则会在校验阶段隔离，不会进入正式订阅；校验明细输出到 `dist/selector-validation-report.json`。

## 去重原则

- 规则 Key 与 `preKeys` 依赖关系必须保持有效。
- 同名规则组只有在执行上下文一致、且规则已被主组完整覆盖时才合并。
- 不同功能、执行条件或动作的规则组分别保留，避免破坏独立启用/停用能力。
- 安装警告、权限、支付、登录确认等高风险规则不作为自动清理目标；由订阅使用者自行决定是否启用。
- 用户指定排除的 `com.xxx.svideo` 不纳入订阅。

## 说明

本项目仅聚合社区规则；规则版权及维护责任归各上游作者。合并后的规则可能存在失效或误触，请按需启用分类，并在使用前检查规则。

## 最近新增规则

- 拼多多：新增「12.12 送你江苏补贴」首页弹窗关闭规则，按快照结构定位右上角关闭节点。
- 广汽本田（`cn.ghac.gha`）：新增首页营销弹窗关闭规则，依据 2026-12-06 GKD 快照定位 `iv_cancel`。


## 订阅使用统计（Cloudflare）

仓库已加入 Cloudflare Worker + D1 统计部署文件，位于 [`analytics/`](analytics/)。统计代理不会改动规则、订阅 ID `957134` 或版本号；启用后需将 GKD 主订阅地址切换为 Worker 的 `/gkd.json5`，版本检查地址会由代理自动转发。部署步骤、隐私口径及回退方式见 [`analytics/README.md`](analytics/README.md)。Cloudflare 资源创建和部署仍需仓库维护者在自己的 Cloudflare 账户中完成。
