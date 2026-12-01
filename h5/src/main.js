import { createApp } from 'vue';
import App from './App.vue';
import router from './router';
import store from './store';

import Vant, { Lazyload } from 'vant';
import 'vant/lib/index.css';
import '@tokens';
import '@/assets/scss/global.scss';
// 阶段修复：移除旧版 litemall iconfont 覆盖。
// 它用 !important 把 .van-icon 的字体族改成 "iconfont","vanIcon"（Vant2 码点），
// 导致 Vant4 自带图标（cart-o/star-o 等）查不到字形而整块空白。

import VueCountdown from '@chenfengyuan/vue-countdown';
import { yuan, dateFormat } from '@/filter';
import goodsDefaultImg from '@/assets/images/goods_default.png';
import SkeletonBlock from '@/components/skeleton-block/index.vue';
import EmptyState from '@/components/empty-state/index.vue';
import ErrorState from '@/components/error-state/index.vue';

const app = createApp(App);

// Vue3 移除 filters：改为全局方法，模板 {{ yuan(x) }} 调用
app.config.globalProperties.yuan = yuan;
app.config.globalProperties.dateFormat = dateFormat;

app.component('VueCountdown', VueCountdown);
app.component('countdown', VueCountdown);
// 阶段2D-2：三态基元全局注册
app.component('SkeletonBlock', SkeletonBlock);
app.component('EmptyState', EmptyState);
app.component('ErrorState', ErrorState);

app.use(store);
app.use(router);
app.use(Vant);
app.use(Lazyload, {
  preLoad: 1.3,
  error: goodsDefaultImg,
  loading: goodsDefaultImg,
  attempt: 1,
  listenEvents: ['scroll'],
  lazyComponent: true
});

app.mount('#app');