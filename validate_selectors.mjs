import fs from 'node:fs';
import JSON5 from 'json5';
import { Selector, createDefaultSelectorTypeModel } from '@gkd-kit/selector';

const input = 'dist/gkd.json5';
const reportPath = 'dist/selector-validation-report.json';
const data = JSON5.parse(fs.readFileSync(input, 'utf8'));
const typeModel = createDefaultSelectorTypeModel();
const invalid = [];
let checked = 0;

function selectorValues(value) {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.flatMap(selectorValues);
  return [];
}

function validateOne(source, context) {
  checked += 1;
  try {
    const compiled = Selector.compile(source);
    const selector = compiled.value;
    const typeErrors = selector.getTypeErrors(typeModel);
    return typeErrors.map((e) => ({
      ...context,
      selector: source,
      reason: '类型错误: ' + e.message,
      expression: e.expression ?? null,
    }));
  } catch (error) {
    return [{
      ...context,
      selector: source,
      reason: error instanceof Error ? error.message : String(error),
    }];
  }
}

function validateRule(rule, context) {
  const errors = [];
  if (typeof rule === 'string') {
    return validateOne(rule, { ...context, field: 'matches' });
  }
  if (!rule || typeof rule !== 'object' || Array.isArray(rule)) return errors;

  for (const field of ['matches', 'anyMatches', 'excludeMatches']) {
    if (!(field in rule)) continue;
    const values = selectorValues(rule[field]);
    if (!values.length) {
      errors.push({ ...context, field, selector: String(rule[field]), reason: '选择器字段不是字符串或字符串数组' });
      continue;
    }
    for (const value of values) errors.push(...validateOne(value, { ...context, field }));
  }
  return errors;
}

function validateGroups(groups, owner) {
  for (const group of groups ?? []) {
    for (const rule of group.rules ?? []) {
      const context = {
        owner,
        group: group.name ?? '未命名规则组',
        ruleKey: rule && typeof rule === 'object' ? rule.key ?? null : null,
      };
      invalid.push(...validateRule(rule, context));
    }
  }
}

// Regression fixtures emitted by Snapshot Manager for nodes without stable id/text.
const generatedSelectorFixtures = [
  '@ViewGroup[clickable=true][visibleToUser=true][longClickable=false][left=1025][top=1470][right=1109][bottom=1554]',
  '@ViewGroup[clickable=true][visibleToUser=true][longClickable=false]',
];
for (const selector of generatedSelectorFixtures) {
  invalid.push(...validateOne(selector, { owner: 'Snapshot Manager fixture', group: 'generated-selector', ruleKey: null, field: 'matches' }));
}

for (const app of data.apps ?? []) validateGroups(app.groups, app.id ?? app.name ?? '未知应用');
for (const group of data.globalGroups ?? []) validateGroups([group], '全局规则');

const report = {
  generatedAt: new Date().toISOString(),
  validator: '@gkd-kit/selector 0.6.1',
  checkedSelectors: checked,
  invalidSelectors: invalid.length,
  details: invalid,
};
fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + '\n');

if (invalid.length) {
  console.error(`GKD 选择器校验失败：检查 ${checked} 个选择器，发现 ${invalid.length} 个错误。`);
  console.error(`详细报告：${reportPath}；为避免静默丢弃规则，本次构建将失败且不会发布新订阅。`);
  process.exitCode = 1;
} else {
  console.log(`GKD 选择器校验通过：检查 ${checked} 个选择器，未发现非法选择器。`);
}
