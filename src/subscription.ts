import { defineGkdSubscription } from '@gkd-kit/define';
import { batchImportApps } from '@gkd-kit/tools';
import categories from './categories';
import globalGroups from './globalGroups';

export default defineGkdSubscription({
  id: 957134,
  name: 'GKD整合订阅',
  version: 0,
  author: 'merged',
  checkUpdateUrl:
    'https://raw.githubusercontent.com/yf9571341941-cmd/My-GKD-Subscription/main/dist/gkd.version.json5',
  supportUri: 'https://github.com/yf9571341941-cmd/My-GKD-Subscription/issues',
  categories,
  globalGroups,
  apps: await batchImportApps(`${import.meta.dirname}/apps`),
});
