<template>
  <div class="app-container tab-merge-page">
    <el-tabs v-model="active">
      <el-tab-pane v-if="canIssue" :label="$t('app.menu.mall_issue')" name="issue" lazy>
        <issue-page />
      </el-tab-pane>
      <el-tab-pane v-if="canKeyword" :label="$t('app.menu.mall_keyword')" name="keyword" lazy>
        <keyword-page />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script>
// 内容配置：通用问题 + 关键词合并（低频文案维护收纳进系统-配置管理）；支持 ?tab=keyword 直达
import IssuePage from '@/views/mall/issue.vue'
import KeywordPage from '@/views/mall/keyword.vue'
import checkPermission from '@/utils/permission'

export default {
  name: 'SysContent',
  components: { IssuePage, KeywordPage },
  data() {
    const canIssue = checkPermission(['GET /leomall/admin/issue/list'])
    const canKeyword = checkPermission(['GET /leomall/admin/keyword/list'])
    const allowed = [canIssue && 'issue', canKeyword && 'keyword'].filter(Boolean)
    const queryTab = this.$route.query.tab
    return {
      canIssue,
      canKeyword,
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