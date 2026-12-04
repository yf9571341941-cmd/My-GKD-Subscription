import fs from 'node:fs';
import JSON5 from 'json5';
import { Selector, createDefaultSelectorTypeModel } from '@gkd-kit/selector';

const input = 'dist/gkd.json5';
const reportPath = 'dist/selector-validation-report.json';
const data = JSON5.parse(fs.readFileSync(input, 'utf8'));
const typeModel = createDefaultSelectorTypeModel();
const invalid = [];
let checked = 0;
let removedRules = 0;

function selectorValues(value) {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.flatMap(selectorValues);
  return [];
}

function validateOne(source, context) {
  checked += 1;
  try {
    const compiled = Selector.compile(source);
    const selector = compiled.value; // Throws the parser's exact syntax error on failure.
    const typeErrors = selector.getTypeErrors(typeModel);
    if (typeErrors.length) {
      return typeErrors.map((e) => ({
        ...context,
        selector: source,
        reason: '类型错误: ' + e.message,
        expression: e.expression ?? null,
      }));
    }
    return [];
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
    for (const value of values) {
      errors.push(...validateOne(value, { ...context, field }));
    }
  }
  return errors;
}

function filterGroups(groups, owner) {
  const keptGroups = [];
  for (const group of groups ?? []) {
    const keptRules = [];
    for (const rule of group.rules ?? []) {
      const context = {
        owner,
        group: group.name ?? '未命名规则组',
        ruleKey: rule && typeof rule === 'object' ? rule.key ?? null : null,
      };
      const errors = validateRule(rule, context);
      if (errors.length) {
        invalid.push(...errors);
        removedRules += 1;
      } else {
        keptRules.push(rule);
      }
    }
    if (keptRules.length) {
      group.rules = keptRules;
      keptGroups.push(group);
    }
  }
  return keptGroups;
}

for (const app of data.apps ?? []) {
  app.groups = filterGroups(app.groups, app.id ?? app.name ?? '未知应用');
}
for (const group of data.globalGroups ?? []) {
  const kept = filterGroups([group], '全局规则');
  if (kept.length) {
    // filterGroups mutates the group and returns it only when at least one rule remains.
  } else {
    group.__drop = true;
  }
}
data.globalGroups = (data.globalGroups ?? []).filter((g) => !g.__drop);
data.apps = (data.apps ?? []).filter((a) => (a.groups ?? []).length > 0);

fs.writeFileSync(input, JSON.stringify(data));
fs.writeFileSync(reportPath, JSON.stringify({
  generatedAt: new Date().toISOString(),
  validator: '@gkd-kit/selector 0.6.1',
  checkedSelectors: checked,
  removedRules,
  invalidSelectors: invalid.length,
  details: invalid,
}, null, 2) + '\n');

console.log(`GKD 选择器校验: 检查 ${checked} 个选择器；隔离 ${removedRules} 条含非法选择器的规则；发现 ${invalid.length} 个错误。`);
if (invalid.length) {
  console.log(`详细报告: ${reportPath}`);
}
