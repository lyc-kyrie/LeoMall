import router from './router'
import store from './store'
import { ElMessage as Message } from 'element-plus'
import NProgress from 'nprogress' // progress bar
import 'nprogress/nprogress.css'// progress bar style
import { getToken } from '@/utils/auth' // getToken from cookie

NProgress.configure({ showSpinner: false })// NProgress Configuration

// permission judge function
function hasPermission(perms, permissions) {
  if (perms.indexOf('*') >= 0) return true // admin permission passed directly
  if (!permissions) return true
  return perms.some(perm => permissions.indexOf(perm) >= 0)
}

const whiteList = ['/login', '/auth-redirect']// no redirect whitelist

router.beforeEach((to, from, next) => {
  NProgress.start() // start progress bar
  if (getToken()) { // determine if there has token
    /* has token*/
    if (to.path === '/login') {
      next({ path: '/' })
      NProgress.done() // if current page is dashboard will not trigger	afterEach hook, so manually handle it
    } else if (store.getters.perms.length === 0) { // 判断当前用户是否已拉取完user_info信息
      store.dispatch('GetUserInfo').then(res => { // 拉取user_info
        const perms = res.data.data.perms // note: perms must be a array! such as: ['GET /aaa','POST /bbb']
        store.dispatch('GenerateRoutes', { perms }).then(() => { // 根据perms权限生成可访问的路由表
          store.getters.addRoutes.forEach(r => router.addRoute(r)) // 动态添加可访问路由表
          // P0-3：初始弱口令标记来自 GetUserInfo（后端 /auth/info 下发），
          // 不再读 sessionStorage，刷新/新窗口/别处改密后都能与后端保持一致
          if (store.getters.mustChangePassword && to.path !== '/profile/password') {
            next({ path: '/profile/password', replace: true })
          } else {
            // vue-router 4 在守卫之前就会解析 redirect：若刷新时访问的是尚未注册的动态路由，
            // to 已经被 catch-all 改写成 /404，直接用 {...to} 会永远停在 404。
            // 用 redirectedFrom 回到用户真正请求的地址，addRoute 之后再重新解析。
            next({ ...(to.redirectedFrom || to), replace: true }) // hack方法 确保addRoutes已完成 ,set the replace: true so the navigation will not leave a history record
          }
        })
      }).catch((err) => {
        store.dispatch('FedLogOut').then(() => {
          Message.error(err || 'Verification failed, please login again')
          next({ path: '/' })
        })
      })
    } else if (to.path === '/profile/password') {
      // P0-3：改密页直通，避免对同一路径反复重定向造成「点了没反应」
      next()
    } else if (store.getters.mustChangePassword) {
      // P0-3：初始弱口令未修改，除改密页外一律拦截（服务端另有 608 兜底）
      next({ path: '/profile/password', replace: true })
    } else if (hasPermission(store.getters.perms, to.meta.perms)) {
      next()
    } else {
      next({ path: '/401', replace: true, query: { noGoBack: true }})
    }
  } else {
    /* has no token*/
    if (whiteList.indexOf(to.path) !== -1) { // 在免登录白名单，直接进入
      next()
    } else {
      next(`/login?redirect=${to.path}`) // 否则全部重定向到登录页
      NProgress.done() // if current page is login will not trigger afterEach hook, so manually handle it
    }
  }
})

router.afterEach(() => {
  NProgress.done() // finish progress bar
})
