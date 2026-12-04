<template>
  <div class="app-container tab-merge-page">
    <el-tabs v-model="active">
      <el-tab-pane v-if="canSessions" :label="$t('app.menu.agent_sessions')" name="sessions" lazy>
        <agent-sessions />
      </el-tab-pane>
      <el-tab-pane v-if="canStats" :label="$t('app.menu.agent_stats')" name="stats" lazy>
        <agent-stats />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script>
// 智能助手两页合一：会话记录/推荐效果 tab 切换，按权限显隐；支持 ?tab=stats 直达（首页 AI 导购卡片入口）
import AgentSessions from './sessions.vue'
import AgentStats from './stats.vue'
import checkPermission from '@/utils/permission'

export default {
  name: 'Agent',
  components: { AgentSessions, AgentStats },
  data() {
    const canSessions = checkPermission(['GET /leomall/admin/agent/sessions'])
    const canStats = checkPermission(['GET /leomall/admin/agent/stats'])
    const allowed = [canSessions && 'sessions', canStats && 'stats'].filter(Boolean)
    const queryTab = this.$route.query.tab
    return {
      canSessions,
      canStats,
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