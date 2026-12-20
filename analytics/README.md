# GKD 订阅统计部署

本服务是订阅反向代理：GKD 请求 Worker，Worker 从原 GitHub Raw 地址读取文件并记录匿名化请求统计。它只把订阅文件内的 checkUpdateUrl 指向 Worker 的 /gkd.version.json5，以便统计版本检查；规则内容、订阅 ID 和 version 数值保持不变。

## 部署（Cloudflare 免费套餐）

1. 在 Cloudflare 创建 D1 数据库，名称填写 `my-gkd-subscription-stats`。
2. 在 D1 控制台执行 `schema.sql`。
3. 将 D1 数据库 ID 填入本目录 `wrangler.toml` 的 `database_id`。
4. 在 Cloudflare Workers 中部署本目录 Worker（可用 Wrangler CLI）：
   - `cd analytics`
   - `npx wrangler secret put ADMIN_TOKEN`，设置足够长的随机管理令牌
   - `npx wrangler secret put ANALYTICS_SALT`，设置另一条随机盐值
   - `npx wrangler deploy`
5. 部署成功后，先打开 Worker 根地址，输入 ADMIN_TOKEN，确认统计面板可用。
6. 在 GKD 中把主订阅地址改为 `https://你的-worker域名/gkd.json5`。Worker 会在返回时将内嵌的 checkUpdateUrl 路由到同域名的 `/gkd.version.json5`，不需要手工修改订阅 ID 或版本号。
7. 将订阅的版本检查地址改为 `https://你的-worker域名/gkd.version.json5`。仓库生成文件中的 checkUpdateUrl 目前仍指向原 GitHub Raw；若 GKD 会读取订阅内的 checkUpdateUrl，请在后续确认后再切换此字段，避免误改现有订阅文件。

## 统计口径与隐私

- 统计 GET 请求；HEAD 请求不计数。
- 同一天同一 IP+User-Agent 组合对同一端点只计一次。
- 原始 IP 不写入数据库；只保存带私有盐值的 SHA-256 哈希。
- IP/UA 哈希不是可靠设备 ID，VPN、运营商 NAT、动态 IP、UA 变化都会影响估算。
- 统计仅从切换到 Worker 的时间开始，不会补回历史订阅用户。数据库中的 subscription_total 是每日去重来源数的累计值，不是原始 HTTP 请求总数。
- Worker 故障时，GKD 可能无法更新；可随时把 GKD 地址改回原始 GitHub Raw 地址。
- 不要把 ADMIN_TOKEN 或 ANALYTICS_SALT 提交到 GitHub。
