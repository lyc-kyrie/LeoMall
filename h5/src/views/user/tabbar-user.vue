<template>
  <div class="tabbar-user">
    <user-header/>
    <order-group/>
    <coupon-group/>
    <user-module/>
  </div>
</template>

<script>
import userHeader from './tabbar-user-header';
import orderGroup from './tabbar-user-order';
import couponGroup from './tabbar-user-coupon';
import userModule from './tabbar-user-module';

export default {
  // 「我的」页只对已登录用户开放（路由守卫默认拒绝），
  // 所以这里不需要再算 isLogin —— 改造前的匿名分支是永远走不到的死代码。
  name: 'tabbar-user',

  components: {
    [userHeader.name]: userHeader,
    [orderGroup.name]: orderGroup,
    [couponGroup.name]: couponGroup,
    [userModule.name]: userModule
  }
};
</script>


<style scoped lang="scss">
/* 阶段2D-3：间距由各子组件卡片自带 margin 承担 */
.tabbar-user {
  padding-bottom: 12px;
}
</style>
