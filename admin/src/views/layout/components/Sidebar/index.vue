<template>
  <div class="sidebar-inner">
    <div class="sidebar-logo">
      <img class="sidebar-logo-mark" src="/favicon.ico" alt="LeoMall" />
      <div class="sidebar-logo-text">LeoMall 管理端</div>
    </div>
    <el-scrollbar wrap-class="scrollbar-wrapper">
      <el-menu
        :show-timeout="200"
        :default-active="$route.path"
        :collapse="isCollapse"
        :collapse-transition="false"
        mode="vertical"
      >
        <sidebar-item v-for="route in permission_routes" :key="route.path" :item="route" :base-path="route.path" />
      </el-menu>
    </el-scrollbar>
  </div>
</template>

<script>
import { mapGetters } from 'vuex'
import SidebarItem from './SidebarItem'
import { listOrder } from '@/api/order'
import { listAftersale } from '@/api/aftersale'
import checkPermission from '@/utils/permission'

export default {
  components: { SidebarItem },
  // 向 Item 注入待办计数（meta.badge key → 数量），订单组 badge 为两项之和
  provide() {
    return { menuBadges: this.badges }
  },
  data() {
    return {
      badges: { orderTodo: 0, aftersaleTodo: 0, orderTotal: 0 },
      badgeTimer: null
    }
  },
  computed: {
    ...mapGetters([
      'permission_routes',
      'sidebar'
    ]),
    isCollapse() {
      return !this.sidebar.opened
    }
  },
  mounted() {
    this.refreshBadges()
    this.badgeTimer = setInterval(this.refreshBadges, 60000)
  },
  beforeUnmount() {
    clearInterval(this.badgeTimer)
  },
  methods: {
    refreshBadges() {
      // P0-3：初始密码未修改时业务接口会被后端拒绝（608），这里不再空跑
      if (this.$store.getters.mustChangePassword) {
        return
      }
      if (checkPermission(['GET /leomall/admin/order/list'])) {
        listOrder({ page: 1, limit: 1, orderStatusArray: [201], sort: 'add_time', order: 'desc' }).then(response => {
          this.badges.orderTodo = response.data.data.total || 0
          this.badges.orderTotal = this.badges.orderTodo + this.badges.aftersaleTodo
        }).catch(() => {})
      }
      if (checkPermission(['GET /leomall/admin/aftersale/list'])) {
        listAftersale({ page: 1, limit: 1, status: 1 }).then(response => {
          this.badges.aftersaleTodo = response.data.data.total || 0
          this.badges.orderTotal = this.badges.orderTodo + this.badges.aftersaleTodo
        }).catch(() => {})
      }
    }
  }
}
</script>

<style scoped>
.sidebar-inner {
  height: 100%;
}
</style>