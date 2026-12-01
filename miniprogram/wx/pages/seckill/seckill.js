var util = require('../../utils/util.js');
var api = require('../../config/api.js');

var app = getApp();

// 轮询间隔与上限：1s × 15 次；超限提示用户稍后到「我的优惠券」查看
var POLL_INTERVAL_MS = 1000;
var POLL_MAX_ATTEMPTS = 15;

Page({
  data: {
    activities: [],
    claimingId: null,
    showPage: false
  },

  onLoad: function () {
    this.getList();
  },

  onUnload: function () {
    this.clearPoll();
  },

  onPullDownRefresh: function () {
    this.getList();
    wx.stopPullDownRefresh();
  },

  getList: function () {
    let that = this;
    util.request(api.SeckillList).then(function (res) {
      if (res.errno === 0) {
        let list = (res.data.list || []).map(function (item) {
          item.beginText = that.formatTime(item.beginTime);
          item.endText = that.formatTime(item.endTime);
          item.statusText = item.status === 'NOT_START' ? '即将开抢'
            : item.status === 'ENDED' ? '已结束' : '抢购中';
          item.buttonText = item.status === 'NOT_START' ? '未开始'
            : item.status === 'ENDED' ? '已结束' : '马上抢';
          return item;
        });
        that.setData({
          activities: list,
          showPage: true
        });
      } else {
        util.showErrorToast(res.errmsg);
      }
    });
  },

  formatTime: function (time) {
    // 后端 LocalDateTime 序列化为 yyyy-MM-ddTHH:mm:ss，展示到分钟
    return time ? String(time).replace('T', ' ').substring(0, 16) : '';
  },

  onClaim: function (e) {
    if (!app.globalData.hasLogin) {
      wx.navigateTo({
        url: '/pages/auth/login/login'
      });
      return;
    }
    if (this.data.claimingId !== null) {
      wx.showToast({ title: '正在处理上一笔抢购', icon: 'none' });
      return;
    }
    let couponId = e.currentTarget.dataset.id;
    let that = this;
    that.setData({ claimingId: couponId });
    util.request(api.SeckillClaim + couponId, {}, 'POST').then(function (res) {
      if (res.errno === 0) {
        wx.showToast({ title: '已受理，确认中…', icon: 'none' });
        that.pollResult(couponId, res.data.claimId, 0);
      } else {
        that.setData({ claimingId: null });
        util.showErrorToast(res.errmsg);
      }
    }).catch(function () {
      // util.request 对非 200(如限流 429) reject，统一提示
      that.setData({ claimingId: null });
      util.showErrorToast('操作过于频繁，请稍后再试');
    });
  },

  pollResult: function (couponId, claimId, attempt) {
    let that = this;
    util.request(api.SeckillResult, { claimId: claimId, couponId: couponId }).then(function (res) {
      if (res.errno !== 0) {
        that.retryOrFail(couponId, claimId, attempt);
        return;
      }
      let status = res.data.status;
      if (status === 'SUCCESS') {
        that.setData({ claimingId: null });
        wx.showModal({
          title: '抢购成功',
          content: '优惠券已放入你的账户',
          confirmText: '去查看',
          cancelText: '继续抢购',
          success: function (r) {
            if (r.confirm) {
              wx.navigateTo({ url: '/pages/ucenter/couponList/couponList' });
            }
          }
        });
        return;
      }
      if (status === 'FAILED') {
        that.setData({ claimingId: null });
        util.showErrorToast('抢购失败，可重试');
        return;
      }
      // PROCESSING：继续轮询
      that.retryOrFail(couponId, claimId, attempt);
    }).catch(function () {
      // 单次查询失败不终止轮询（网络抖动）
      that.retryOrFail(couponId, claimId, attempt);
    });
  },

  retryOrFail: function (couponId, claimId, attempt) {
    let that = this;
    if (attempt + 1 >= POLL_MAX_ATTEMPTS) {
      that.setData({ claimingId: null });
      wx.showToast({ title: '仍在处理中，请稍后到我的优惠券查看', icon: 'none' });
      return;
    }
    that.pollTimer = setTimeout(function () {
      that.pollResult(couponId, claimId, attempt + 1);
    }, POLL_INTERVAL_MS);
  },

  clearPoll: function () {
    if (this.pollTimer) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }
});