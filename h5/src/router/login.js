export default [
  {
    path: '/login',
    name: 'login',
    meta: {
      showHeader:false,
      title:"登录"
    },
    component: () => import('@/views/login/login')
  },
  {
    path: '/login/registerGetCode',
    name: 'registerGetCode',
    component: () => import('@/views/login/register-getCode')
  },
  {
    path: '/login/registerSubmit/:phone',
    name: 'registerSubmit',
    props: true,
    component: () => import('@/views/login/register-submit')
  },
  {
    path: '/login/registerStatus/:status',
    name: 'registerStatus',
    props: true,
    component: () => import('@/views/login/register-status')
  },
  {
    path: '/login/forget',
    name: 'forget',
    component: () => import('@/views/login/forget')
  },
  {
    path: '/login/forget/reset',
    name: 'forgetReset',
    component: () => import('@/views/login/forget-reset')
  },
  {
    path: '/login/forget/reset/:status',
    name: 'forgetStatus',
    props: true,
    component: () => import('@/views/login/forget-status')
  },
  // F-08（2026-12-17）：用户协议与隐私政策，挂在 /login 下以沿用认证页白名单，未登录可读
  {
    path: '/login/agreement',
    name: 'agreement',
    meta: { showHeader: true, title: '用户协议' },
    props: { kind: 'agreement' },
    component: () => import('@/views/login/legal')
  },
  {
    path: '/login/privacy',
    name: 'privacy',
    meta: { showHeader: true, title: '隐私政策' },
    props: { kind: 'privacy' },
    component: () => import('@/views/login/legal')
  }
];
