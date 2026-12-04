import Cookies from 'js-cookie'

// 阶段2D-4a：EP size 仅 default/small/large；旧 element-ui 的 medium/mini 归一化
const normalizeSize = s => ({ medium: 'default', mini: 'small' }[s] || (['default', 'small', 'large'].includes(s) ? s : 'default'))

const app = {
  state: {
    sidebar: {
      // 2026-12 导航重构：cookie key 升版，让旧「折叠」偏好一次性重置为默认展开
      opened: !+Cookies.get('sidebarStatusV2'),
      withoutAnimation: false
    },
    device: 'desktop',
    language: Cookies.get('language') || 'en',
    size: normalizeSize(Cookies.get('size'))
  },
  mutations: {
    TOGGLE_SIDEBAR: state => {
      if (state.sidebar.opened) {
        Cookies.set('sidebarStatusV2', 1)
      } else {
        Cookies.set('sidebarStatusV2', 0)
      }
      state.sidebar.opened = !state.sidebar.opened
      state.sidebar.withoutAnimation = false
    },
    CLOSE_SIDEBAR: (state, withoutAnimation) => {
      Cookies.set('sidebarStatusV2', 1)
      state.sidebar.opened = false
      state.sidebar.withoutAnimation = withoutAnimation
    },
    TOGGLE_DEVICE: (state, device) => {
      state.device = device
    },
    SET_LANGUAGE: (state, language) => {
      state.language = language
      Cookies.set('language', language)
    },
    SET_SIZE: (state, size) => {
      state.size = normalizeSize(size)
      Cookies.set('size', state.size)
    }
  },
  actions: {
    toggleSideBar({ commit }) {
      commit('TOGGLE_SIDEBAR')
    },
    closeSideBar({ commit }, { withoutAnimation }) {
      commit('CLOSE_SIDEBAR', withoutAnimation)
    },
    toggleDevice({ commit }, device) {
      commit('TOGGLE_DEVICE', device)
    },
    setLanguage({ commit }, language) {
      commit('SET_LANGUAGE', language)
    },
    setSize({ commit }, size) {
      commit('SET_SIZE', size)
    }
  }
}

export default app
