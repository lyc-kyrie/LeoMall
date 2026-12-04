<template>
  <div class="app-container tab-merge-page">
    <el-tabs v-model="active">
      <el-tab-pane v-if="canUser" :label="$t('app.menu.stat_user')" name="user" lazy>
        <stat-user />
      </el-tab-pane>
      <el-tab-pane v-if="canOrder" :label="$t('app.menu.stat_order')" name="order" lazy>
        <stat-order />
      </el-tab-pane>
      <el-tab-pane v-if="canGoods" :label="$t('app.menu.stat_goods')" name="goods" lazy>
        <stat-goods />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script>
// 统计三页合一：用户/订单/商品统计 tab 切换，按权限显隐；支持 ?tab= 直达
import StatUser from './user.vue'
import StatOrder from './order.vue'
import StatGoods from './goods.vue'
import checkPermission from '@/utils/permission'

export default {
  name: 'Stat',
  components: { StatUser, StatOrder, StatGoods },
  data() {
    const canUser = checkPermission(['GET /leomall/admin/stat/user'])
    const canOrder = checkPermission(['GET /leomall/admin/stat/order'])
    const canGoods = checkPermission(['GET /leomall/admin/stat/goods'])
    const allowed = [canUser && 'user', canOrder && 'order', canGoods && 'goods'].filter(Boolean)
    const queryTab = this.$route.query.tab
    return {
      canUser,
      canOrder,
      canGoods,
      active: allowed.includes(queryTab) ? queryTab : allowed[0]
    }
  }
}
</script>

<style scoped>
.tab-merge-page :deep(.el-tab-pane > .app-container) {
  padding: 0;
}
</style>