// 业务功能开关：未启用的业务整组从侧边栏隐藏（hidden 路由仍注册，URL 可直达，便于灰度/演示）
// 需要启用团购时，将 groupon 改为 true 即可恢复「团购规则/团购活动」菜单。
export const featureFlags = {
  groupon: false
}