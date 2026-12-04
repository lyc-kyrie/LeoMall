import { createRouter, createWebHashHistory } from 'vue-router'

/* Layout */
import Layout from '@/views/layout/Layout'
import { featureFlags } from '@/settings'

/** note: Submenu only appear when children.length>=1
 *  detail see  https://panjiachen.github.io/vue-admin-template/guide/essentials/router-and-nav.html
 **/

/**
* hidden: true                   if `hidden:true` will not show in the sidebar(default is false)
* alwaysShow: true               if set true, will always show the root menu, whatever its child routes length
*                                if not set alwaysShow, only more than one route under the children
*                                it will becomes nested mode, otherwise not show the root menu
* redirect: noredirect           if `redirect:noredirect` will no redirect in the breadcrumb
* name:'router-name'             the name is used by <keep-alive> (must set!!!)
* meta : {
    perms: ['GET /aaa','POST /bbb']     will control the page perms (you can set multiple perms)
    title: 'title'               the name show in submenu and breadcrumb (recommend set)
    icon: 'svg-name'             the icon show in the sidebar,
    badge: 'key'                 sidebar badge key (see Sidebar/index.vue menuBadges)
    noCache: true                if true ,the page will no be cached(default is false)
  }
**/
export const constantRoutes = [
  {
    path: '/redirect',
    component: Layout,
    hidden: true,
    children: [
      {
        path: '/redirect/:path(.*)',
        component: () => import('@/views/redirect/index')
      }
    ]
  },
  {
    path: '/login',
    component: () => import('@/views/login/index'),
    hidden: true
  },
  {
    path: '/auth-redirect',
    component: () => import('@/views/login/authredirect'),
    hidden: true
  },
  {
    path: '/404',
    component: () => import('@/views/errorPage/404'),
    hidden: true
  },
  {
    path: '/401',
    component: () => import('@/views/errorPage/401'),
    hidden: true
  },
  {
    path: '',
    component: Layout,
    // 必须是绝对路径：vue-router 4 会把字符串 redirect 按「当前所在路径」解析，
    // 从 /profile/password 跳到 "/" 时 'dashboard' 会变成 /profile/dashboard → 落 404。
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        component: () => import('@/views/dashboard/index'),
        name: 'Dashboard',
        meta: { title: 'app.menu.dashboard', icon: 'dashboard', affix: true }
      }
    ]
  }
]

/**
 * 侧边栏信息架构（2026-12 重构）：
 * 首页 / 商品 / 订单 / 用户 / 营销 / 数据 / 系统（含配置）—— 每个顶级菜单唯一语义图标。
 * - 订单/售后从「商场管理」提升为顶级「订单管理」，带待处理数 badge
 * - 类目/品牌归入商品；行政区域/对象存储/内容配置归入系统-配置管理
 * - 收藏/足迹/搜索历史/收货地址降级为 hidden 路由（保留 URL 直达，不再占菜单）
 * - 统计三页合一、智能助手两页合一（tab 切换）
 * - 外链菜单整体移除；团购按 featureFlags.groupon 显隐
 */
export const asyncRoutes = [
  {
    path: '/goods',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'goodsManage',
    meta: {
      title: 'app.menu.goods',
      icon: 'list'
    },
    children: [
      {
        path: 'list',
        component: () => import('@/views/goods/list'),
        name: 'goodsList',
        meta: {
          perms: ['GET /leomall/admin/goods/list', 'POST /leomall/admin/goods/delete'],
          title: 'app.menu.goods_list',
          noCache: true
        }
      },
      {
        path: 'create',
        component: () => import('@/views/goods/create'),
        name: 'goodsCreate',
        meta: {
          perms: ['POST /leomall/admin/goods/create'],
          title: 'app.menu.goods_create',
          noCache: true
        }
      },
      {
        path: 'edit',
        component: () => import('@/views/goods/edit'),
        name: 'goodsEdit',
        meta: {
          perms: ['GET /leomall/admin/goods/detail', 'POST /leomall/admin/goods/update', 'POST /leomall/admin/goods/catAndBrand'],
          title: 'app.menu.goods_edit',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'category',
        component: () => import('@/views/mall/category'),
        name: 'category',
        meta: {
          perms: ['GET /leomall/admin/category/list', 'POST /leomall/admin/category/create', 'GET /leomall/admin/category/read', 'POST /leomall/admin/category/update', 'POST /leomall/admin/category/delete'],
          title: 'app.menu.mall_category',
          noCache: true
        }
      },
      {
        path: 'brand',
        component: () => import('@/views/mall/brand'),
        name: 'brand',
        meta: {
          perms: ['GET /leomall/admin/brand/list', 'POST /leomall/admin/brand/create', 'GET /leomall/admin/brand/read', 'POST /leomall/admin/brand/update', 'POST /leomall/admin/brand/delete'],
          title: 'app.menu.mall_brand',
          noCache: true
        }
      },
      {
        path: 'comment',
        component: () => import('@/views/goods/comment'),
        name: 'goodsComment',
        meta: {
          perms: ['GET /leomall/admin/comment/list', 'POST /leomall/admin/comment/delete'],
          title: 'app.menu.goods_comment',
          noCache: true
        }
      }
    ]
  },

  {
    path: '/order',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'orderManage',
    meta: {
      title: 'app.menu.order',
      icon: 'shopping',
      badge: 'orderTotal'
    },
    children: [
      {
        path: 'list',
        component: () => import('@/views/mall/order'),
        name: 'order',
        meta: {
          perms: ['GET /leomall/admin/order/list', 'GET /leomall/admin/order/detail', 'POST /leomall/admin/order/ship', 'POST /leomall/admin/order/refund', 'POST /leomall/admin/order/delete', 'POST /leomall/admin/order/reply'],
          title: 'app.menu.order_list',
          badge: 'orderTodo',
          noCache: true
        }
      },
      {
        path: 'aftersale',
        component: () => import('@/views/mall/aftersale'),
        name: 'aftersale',
        meta: {
          perms: ['GET /leomall/admin/aftersale/list', 'GET /leomall/admin/aftersale/detail', 'POST /leomall/admin/order/receive', 'POST /leomall/admin/aftersale/complete', 'POST /leomall/admin/aftersale/reject'],
          title: 'app.menu.mall_aftersale',
          badge: 'aftersaleTodo',
          noCache: true
        }
      }
    ]
  },

  {
    path: '/user',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'userManage',
    meta: {
      title: 'app.menu.user',
      icon: 'peoples'
    },
    children: [
      {
        path: 'user',
        component: () => import('@/views/user/user'),
        name: 'user',
        meta: {
          perms: ['GET /leomall/admin/user/list'],
          title: 'app.menu.user_user',
          noCache: true
        }
      },
      {
        path: 'feedback',
        component: () => import('@/views/user/feedback'),
        name: 'feedback',
        meta: {
          perms: ['GET /leomall/admin/feedback/list'],
          title: 'app.menu.user_feedback',
          noCache: true
        }
      },
      // 低频行为数据：不占菜单，保留路由供会员详情/URL 直达
      {
        path: 'address',
        component: () => import('@/views/user/address'),
        name: 'address',
        meta: {
          perms: ['GET /leomall/admin/address/list'],
          title: 'app.menu.user_address',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'collect',
        component: () => import('@/views/user/collect'),
        name: 'collect',
        meta: {
          perms: ['GET /leomall/admin/collect/list'],
          title: 'app.menu.user_collect',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'footprint',
        component: () => import('@/views/user/footprint'),
        name: 'footprint',
        meta: {
          perms: ['GET /leomall/admin/footprint/list'],
          title: 'app.menu.user_footprint',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'history',
        component: () => import('@/views/user/history'),
        name: 'history',
        meta: {
          perms: ['GET /leomall/admin/history/list'],
          title: 'app.menu.user_history',
          noCache: true
        },
        hidden: true
      }
    ]
  },

  {
    path: '/promotion',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'promotionManage',
    meta: {
      title: 'app.menu.promotion',
      icon: 'money'
    },
    children: [
      {
        path: 'ad',
        component: () => import('@/views/promotion/ad'),
        name: 'ad',
        meta: {
          perms: ['GET /leomall/admin/ad/list', 'POST /leomall/admin/ad/create', 'GET /leomall/admin/ad/read', 'POST /leomall/admin/ad/update', 'POST /leomall/admin/ad/delete'],
          title: 'app.menu.promotion_ad',
          noCache: true
        }
      },
      {
        path: 'coupon',
        component: () => import('@/views/promotion/coupon'),
        name: 'coupon',
        meta: {
          perms: ['GET /leomall/admin/coupon/list', 'POST /leomall/admin/coupon/create', 'POST /leomall/admin/coupon/update', 'POST /leomall/admin/coupon/delete'],
          title: 'app.menu.promotion_coupon',
          noCache: true
        }
      },
      {
        path: 'couponDetail',
        component: () => import('@/views/promotion/couponDetail'),
        name: 'couponDetail',
        meta: {
          perms: ['GET /leomall/admin/coupon/list', 'GET /leomall/admin/coupon/listuser'],
          title: 'app.menu.promotion_coupon_detail',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'topic',
        component: () => import('@/views/promotion/topic'),
        name: 'topic',
        meta: {
          perms: ['GET /leomall/admin/topic/list', 'POST /leomall/admin/topic/create', 'GET /leomall/admin/topic/read', 'POST /leomall/admin/topic/update', 'POST /leomall/admin/topic/delete'],
          title: 'app.menu.promotion_topic',
          noCache: true
        }
      },
      {
        path: 'topic-create',
        component: () => import('@/views/promotion/topicCreate'),
        name: 'topicCreate',
        meta: {
          perms: ['POST /leomall/admin/topic/create'],
          title: 'app.menu.promotion_topic_create',
          noCache: true
        },
        hidden: true
      },
      {
        path: 'topic-edit',
        component: () => import('@/views/promotion/topicEdit'),
        name: 'topicEdit',
        meta: {
          perms: ['GET /leomall/admin/topic/read', 'POST /leomall/admin/topic/update'],
          title: 'app.menu.promotion_topic_edit',
          noCache: true
        },
        hidden: true
      },
      // 团购业务未启用时整组隐藏（src/settings.js featureFlags.groupon）
      {
        path: 'groupon-rule',
        component: () => import('@/views/promotion/grouponRule'),
        name: 'grouponRule',
        meta: {
          perms: ['GET /leomall/admin/groupon/list', 'POST /leomall/admin/groupon/create', 'POST /leomall/admin/groupon/update', 'POST /leomall/admin/groupon/delete'],
          title: 'app.menu.promotion_groupon_rule',
          noCache: true
        },
        hidden: !featureFlags.groupon
      },
      {
        path: 'groupon-activity',
        component: () => import('@/views/promotion/grouponActivity'),
        name: 'grouponActivity',
        meta: {
          perms: ['GET /leomall/admin/groupon/listRecord'],
          title: 'app.menu.promotion_groupon_activity',
          noCache: true
        },
        hidden: !featureFlags.groupon
      }
    ]
  },

  {
    path: '/data',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'dataManage',
    meta: {
      title: 'app.menu.data',
      icon: 'chart'
    },
    children: [
      {
        path: 'stat',
        component: () => import('@/views/stat/index'),
        name: 'stat',
        meta: {
          perms: ['GET /leomall/admin/stat/user', 'GET /leomall/admin/stat/order', 'GET /leomall/admin/stat/goods'],
          title: 'app.menu.stat',
          noCache: true
        }
      },
      {
        path: 'agent',
        component: () => import('@/views/agent/index'),
        name: 'agent',
        meta: {
          perms: ['GET /leomall/admin/agent/sessions', 'GET /leomall/admin/agent/stats'],
          title: 'app.menu.agent',
          noCache: true
        }
      }
    ]
  },

  {
    path: '/sys',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'sysManage',
    meta: {
      title: 'app.menu.sys',
      icon: 'lock'
    },
    children: [
      {
        path: 'admin',
        component: () => import('@/views/sys/admin'),
        name: 'admin',
        meta: {
          perms: ['GET /leomall/admin/admin/list', 'POST /leomall/admin/admin/create', 'POST /leomall/admin/admin/update', 'POST /leomall/admin/admin/delete'],
          title: 'app.menu.sys_admin',
          noCache: true
        }
      },
      {
        path: 'role',
        component: () => import('@/views/sys/role'),
        name: 'role',
        meta: {
          perms: ['GET /leomall/admin/role/list', 'POST /leomall/admin/role/create', 'POST /leomall/admin/role/update', 'POST /leomall/admin/role/delete', 'GET /leomall/admin/role/permissions', 'POST /leomall/admin/role/permissions'],
          title: 'app.menu.sys_role',
          noCache: true
        }
      },
      {
        path: 'notice',
        component: () => import('@/views/sys/notice'),
        name: 'sysNotice',
        meta: {
          perms: ['GET /leomall/admin/notice/list', 'POST /leomall/admin/notice/create', 'POST /leomall/admin/notice/update', 'POST /leomall/admin/notice/delete'],
          title: 'app.menu.sys_notice',
          noCache: true
        }
      },
      {
        path: 'log',
        component: () => import('@/views/sys/log'),
        name: 'log',
        meta: {
          perms: ['GET /leomall/admin/log/list'],
          title: 'app.menu.sys_log',
          noCache: true
        }
      },
      // 配置管理收纳为系统管理下的二级分组（无 component，vue-router4 会跳过该层渲染）
      {
        path: '/sys/config',
        alwaysShow: true,
        name: 'configManage',
        meta: {
          title: 'app.menu.config',
          icon: 'edit'
        },
        children: [
          {
            path: 'mall',
            component: () => import('@/views/config/mall'),
            name: 'configMall',
            meta: {
              perms: ['GET /leomall/admin/config/mall', 'POST /leomall/admin/config/mall'],
              title: 'app.menu.config_mall',
              noCache: true
            }
          },
          {
            path: 'express',
            component: () => import('@/views/config/express'),
            name: 'configExpress',
            meta: {
              perms: ['GET /leomall/admin/config/express', 'POST /leomall/admin/config/express'],
              title: 'app.menu.config_express',
              noCache: true
            }
          },
          {
            path: 'order',
            component: () => import('@/views/config/order'),
            name: 'configOrder',
            meta: {
              perms: ['GET /leomall/admin/config/order', 'POST /leomall/admin/config/order'],
              title: 'app.menu.config_order',
              noCache: true
            }
          },
          {
            path: 'wx',
            component: () => import('@/views/config/wx'),
            name: 'configWx',
            meta: {
              perms: ['GET /leomall/admin/config/wx', 'POST /leomall/admin/config/wx'],
              title: 'app.menu.config_wx',
              noCache: true
            }
          },
          {
            path: 'os',
            component: () => import('@/views/sys/os'),
            name: 'os',
            meta: {
              perms: ['GET /leomall/admin/storage/list', 'POST /leomall/admin/storage/create', 'POST /leomall/admin/storage/update', 'POST /leomall/admin/storage/delete'],
              title: 'app.menu.sys_os',
              noCache: true
            }
          },
          {
            path: 'region',
            component: () => import('@/views/mall/region'),
            name: 'region',
            meta: {
              title: 'app.menu.mall_region',
              noCache: true
            }
          },
          {
            path: 'content',
            component: () => import('@/views/sys/content'),
            name: 'sysContent',
            meta: {
              perms: ['GET /leomall/admin/issue/list', 'GET /leomall/admin/keyword/list'],
              title: 'app.menu.sys_content',
              noCache: true
            }
          }
        ]
      }
    ]
  },

  {
    path: '/profile',
    component: Layout,
    redirect: 'noredirect',
    alwaysShow: true,
    name: 'profileManage',
    children: [
      {
        path: 'password',
        component: () => import('@/views/profile/password'),
        name: 'password',
        meta: { title: 'app.menu.profile_password', noCache: true }
      },
      {
        path: 'notice',
        component: () => import('@/views/profile/notice'),
        name: 'notice',
        meta: { title: 'app.menu.profile_notice', noCache: true }
      }
    ],
    hidden: true
  },

  // 旧路径兼容：重构前的收藏级入口重定向到新位置（不进菜单）
  {
    path: '/mall',
    component: Layout,
    hidden: true,
    children: [
      { path: 'order', redirect: '/order/list' },
      { path: 'aftersale', redirect: '/order/aftersale' },
      { path: 'category', redirect: '/goods/category' },
      { path: 'brand', redirect: '/goods/brand' },
      { path: 'region', redirect: '/sys/config/region' },
      { path: 'issue', redirect: '/sys/config/content' },
      { path: 'keyword', redirect: '/sys/config/content?tab=keyword' }
    ]
  },
  {
    path: '/stat',
    component: Layout,
    hidden: true,
    children: [
      { path: 'user', redirect: '/data/stat' },
      { path: 'order', redirect: '/data/stat?tab=order' },
      { path: 'goods', redirect: '/data/stat?tab=goods' }
    ]
  },
  {
    path: '/agent',
    component: Layout,
    hidden: true,
    children: [
      { path: 'sessions', redirect: '/data/agent' },
      { path: 'stats', redirect: '/data/agent?tab=stats' }
    ]
  },
  {
    path: '/config',
    component: Layout,
    hidden: true,
    children: [
      { path: 'mall', redirect: '/sys/config/mall' },
      { path: 'express', redirect: '/sys/config/express' },
      { path: 'order', redirect: '/sys/config/order' },
      { path: 'wx', redirect: '/sys/config/wx' }
    ]
  },

  { path: '/:pathMatch(.*)*', redirect: '/404', hidden: true }
]

const newInstance = () => createRouter({
  history: createWebHashHistory(),
  scrollBehavior: () => ({ top: 0 }),
  routes: constantRoutes
})

const router = newInstance()

// 阶段2D-4a：vue-router4 无 matcher 替换 hack，改为按名移除动态路由
const constantNames = new Set(
  constantRoutes.flatMap(r => [r.name, ...(r.children || []).map(c => c.name)]).filter(Boolean)
)
export function resetRouter() {
  router.getRoutes().forEach(r => {
    if (r.name && !constantNames.has(r.name)) router.removeRoute(r.name)
  })
}

export default router