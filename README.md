# My GKD Subscription

个人维护的 GKD 多源整合订阅。GitHub Actions 每天自动拉取上游规则、合并去重，并使用 GKD 官方选择器解析器检查语法和属性类型后再发布。

## 订阅地址

主订阅：
```
https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.json5
```

版本检查文件：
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

每日自动更新，也可在仓库 Actions 页面手动运行 **Update GKD subscription**。

## 选择器校验\n\n每次构建使用 `@gkd-kit/selector` 官方解析器检查 `matches`、`anyMatches`、`excludeMatches`。含非法选择器的规则会单独隔离，不会进入正式订阅；其余有效规则继续保留。校验明细输出到 `dist/selector-validation-report.json`。无法仅凭语法安全修复的选择器不会被自动改写，以免改变规则含义。\n\n## 说明

本项目仅聚合社区规则；规则版权及维护责任归各上游作者。合并后的规则可能存在失效或误触，请按需启用分类，并在使用前检查规则。
