<template>
  <div class="seckill-page">
    <div class="seckill-banner">
      <h2>限时秒杀</h2>
      <p>限量优惠券 · 先到先得</p>
    </div>

    <van-empty v-if="!loading && activities.length === 0" description="暂无秒杀活动" />

    <div class="seckill-card" v-for="item in activities" :key="item.couponId">
      <div class="seckill-card__left">
        <h3><span>¥</span>{{ item.discount }}</h3>
        <p>满 {{ item.min }} 元可用</p>
      </div>
      <div class="seckill-card__main">
        <div class="seckill-card__title">
          <span class="name">{{ item.name }}</span>
          <van-tag :type="statusTagType(item.status)">{{ statusText(item.status) }}</van-tag>
        </div>
        <p class="desc">{{ item.desc }}<template v-if="item.tag"> · {{ item.tag }}</template></p>
        <p class="time">{{ formatTime(item.beginTime) }} ~ {{ formatTime(item.endTime) }}</p>
        <p class="meta">限量 {{ item.stock }} 张 · 每人限领 {{ item.limit }} 张</p>
      </div>
      <div class="seckill-card__action">
        <van-button round
                    type="danger"
                    size="small"
                    :disabled="item.status !== 'ONGOING'"
                    :loading="claimingId === item.couponId"
                    loading-text="抢购中"
                    @click="onClaim(item)">
          {{ item.status === 'NOT_START' ? '未开始' : item.status === 'ENDED' ? '已结束' : '马上抢' }}
        </van-button>
      </div>
    </div>
  </div>
</template>

<script>
import { seckillList, seckillClaim, seckillResult } from '@/api/api';
import { Button, Tag, Empty, showSuccessToast, showFailToast, showToast, showDialog } from 'vant';
import { redirectToLogin } from '@/utils/login-state';

// 轮询间隔与上限：1s × 15 次；超限提示用户稍后到「我的优惠券」查看
const POLL_INTERVAL_MS = 1000;
const POLL_MAX_ATTEMPTS = 15;

export default {
  name: 'seckill',

  data() {
    return {
      activities: [],
      loading: true,
      claimingId: null,
      pollTimer: null
    };
  },

  created() {
    this.loadList();
  },

  beforeUnmount() {
    this.clearPoll();
  },

  methods: {
    loadList() {
      this.loading = true;
      seckillList().then(res => {
        this.activities = res.data.data.list || [];
        this.loading = false;
      }).catch(err => {
        this.loading = false;
        showFailToast(this.extractErrMsg(err) || '秒杀活动加载失败');
      });
    },

    statusText(status) {
      if (status === 'NOT_START') return '即将开抢';
      if (status === 'ENDED') return '已结束';
      return '抢购中';
    },

    statusTagType(status) {
      if (status === 'NOT_START') return 'primary';
      if (status === 'ENDED') return 'default';
      return 'danger';
    },

    formatTime(time) {
      // 后端 LocalDateTime 序列化为 yyyy-MM-ddTHH:mm:ss，展示到分钟
      return time ? String(time).replace('T', ' ').substring(0, 16) : '';
    },

    onClaim(item) {
      if (this.claimingId !== null) {
        showToast('正在处理上一笔抢购，请稍候');
        return;
      }
      this.claimingId = item.couponId;
      // silentError：限流(429)与业务错误由本页处理，不弹全局超时弹窗
      seckillClaim(item.couponId, { silentError: true }).then(res => {
        const claimId = res.data.data.claimId;
        showToast('已受理，正在确认结果…');
        this.pollResult(item.couponId, claimId, 0);
      }).catch(err => {
        this.claimingId = null;
        // 501 = 未登录 / 登录失效。本请求带 silentError（避免 429 限流被误报成登录超时），
        // 拦截器不会统一跳转，所以必须在这里显式回登录页——否则用户只看到一句"请登录"却停在本页，
        // 反复点击形成"点了没反应"的死循环观感。
        if (err && err.data && err.data.errno === 501) {
          redirectToLogin('登录状态已失效，请重新登录后再抢');
          return;
        }
        showFailToast(this.extractErrMsg(err) || '抢购失败，请稍后再试');
      });
    },

    pollResult(couponId, claimId, attempt) {
      seckillResult({ claimId, couponId }, { silentError: true }).then(res => {
        const status = res.data.data.status;
        if (status === 'SUCCESS') {
          this.claimingId = null;
          showDialog({
            title: '抢购成功',
            message: '优惠券已放入你的账户',
            confirmButtonText: '去查看',
            showCancelButton: true,
            cancelButtonText: '继续抢购'
          }).then(() => {
            this.$router.push('/user/coupon/list/0');
          }).catch(() => {});
          return;
        }
        if (status === 'FAILED') {
          this.claimingId = null;
          showFailToast('抢购失败，库存可能已恢复，可重试');
          return;
        }
        // PROCESSING：继续轮询
        if (attempt + 1 >= POLL_MAX_ATTEMPTS) {
          this.claimingId = null;
          showToast('仍在处理中，请稍后到「我的优惠券」查看');
          return;
        }
        this.pollTimer = setTimeout(() => {
          this.pollResult(couponId, claimId, attempt + 1);
        }, POLL_INTERVAL_MS);
      }).catch(() => {
        // 单次查询失败不终止轮询（网络抖动），超限后放弃
        if (attempt + 1 >= POLL_MAX_ATTEMPTS) {
          this.claimingId = null;
          showToast('结果查询失败，请稍后到「我的优惠券」查看');
          return;
        }
        this.pollTimer = setTimeout(() => {
          this.pollResult(couponId, claimId, attempt + 1);
        }, POLL_INTERVAL_MS);
      });
    },

    clearPoll() {
      if (this.pollTimer) {
        clearTimeout(this.pollTimer);
        this.pollTimer = null;
      }
    },

    extractErrMsg(err) {
      // 业务错误：拦截器 reject(response)；HTTP 错误(429等)：reject(axios error)
      if (err && err.data && err.data.errmsg) return err.data.errmsg;
      if (err && err.response && err.response.data && err.response.data.errmsg) {
        return err.response.data.errmsg;
      }
      return null;
    }
  },

  components: {
    [Button.name]: Button,
    [Tag.name]: Tag,
    [Empty.name]: Empty
  }
};
</script>

<style lang="scss" scoped>
.seckill-page {
  min-height: 100vh;
  background: #f7f8fa;
  padding-bottom: 20px;
}

.seckill-banner {
  background: linear-gradient(135deg, #ee0a24, #ff6034);
  color: #fff;
  padding: 20px 16px;
  h2 { margin: 0; font-size: 22px; }
  p { margin: 4px 0 0; font-size: 12px; opacity: 0.9; }
}

.seckill-card {
  display: flex;
  align-items: center;
  margin: 12px 12px 0;
  padding: 14px 12px;
  background: #fff;
  border-radius: 8px;
  box-shadow: 0 0 4px rgba(0, 0, 0, 0.08);

  &__left {
    flex: 0 0 86px;
    text-align: center;
    color: #ee0a24;
    border-right: 1px dashed #ebedf0;
    h3 { margin: 0; font-size: 24px; span { font-size: 14px; } }
    p { margin: 2px 0 0; font-size: 11px; color: #969799; }
  }

  &__main {
    flex: 1;
    padding: 0 10px;
    overflow: hidden;
    .seckill-card__title {
      display: flex;
      align-items: center;
      gap: 6px;
      .name {
        font-size: 14px;
        font-weight: 600;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
    }
    p { margin: 3px 0 0; font-size: 11px; color: #969799; }
    .desc { color: #646566; }
  }

  &__action {
    flex: 0 0 auto;
  }
}
</style>