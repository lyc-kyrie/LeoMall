<!--
	login.vue —— H5 登录页

	在全链路里的位置：智能导购能发请求的前提。
	登录成功后把 token 写进 localStorage 的 `Authorization`：
	   - 普通接口由 utils/request.js 的请求拦截器读出来塞到 X-Leomall-Token；
	   - 流式接口由 api/agent.js 的 agentChatStream 手写同名请求头。
	所以 AgentChat 的 send() 里只判断 `localStorage.getItem('Authorization')` 是否存在。
-->
<template>
	<div class="login">
		<!-- 品牌头：渐变色方块 logo + 站名 + slogan -->
		<div class="brand_header">
			<div class="brand_mark">L</div>
			<div class="brand_name">LeoMall</div>
			<div class="brand_slogan">品质生活 · 居家严选</div>
		</div>

		<div class="login_card">
			<!-- 账号 / 密码两个字段：md-field 自绘输入框，支持清空与明暗文切换 -->
			<md-field-group>
				<md-field
					v-model="account"
					icon="user-o"
					placeholder="请输入账号"
					right-icon="clear"
					name="user"
					@right-click="clearText"
				/>

				<!-- type 随 visiblePass 在 text/password 间切，右侧图标同步换眼睛 -->
				<md-field
					v-model="password"
					icon="lock"
					placeholder="请输入密码"
					:type="visiblePass ? 'text' : 'password'"
					:right-icon="visiblePass ? 'eye-o' : 'closed-eye'"
					name="password"
					@right-click="visiblePass = !visiblePass"
				/>

				<div class="link_row clearfix">
					<div class="float-l">
						<router-link to="/login/registerGetCode">免费注册</router-link>
					</div>
					<div class="float-r">
						<router-link to="/login/forget">忘记密码</router-link>
					</div>
				</div>

				<!-- F-08：协议同意项（未勾选不允许登录）；链接挂在 /login 白名单路由下，未登录可读 -->
				<div class="agree_row">
					<van-checkbox v-model="agree" icon-size="14px" shape="square"></van-checkbox>
					<span class="agree_text">
						我已阅读并同意
						<router-link to="/login/agreement">《用户协议》</router-link>
						与
						<router-link to="/login/privacy">《隐私政策》</router-link>
					</span>
				</div>

				<!-- 登录按钮：loading 绑定 isLogining，点击调 loginSubmit -->
				<van-button round block type="danger" :loading="isLogining" @click="loginSubmit">登录</van-button>
			</md-field-group>
		</div>

		<div class="text-desc text-center login_footer">内测演示环境 · 不提供真实交易与收款</div>
		<div class="text-desc text-center login_footer">技术支持: LeoMall</div>
	</div>
</template>

<script>
// 字段组件按需注册；接口 / 本地存储 / 校验正则三个工具
import field from '@/components/field/';
import fieldGroup from '@/components/field-group/';

import { authLoginByAccount } from '@/api/api';
import { setLocalStorage } from '@/utils/local-storage';
import { emailReg, mobileReg } from '@/utils/validate';

import { showFailToast } from 'vant';


export default {
  name: 'login-request',
  components: {
    // [Component.name] 动态键：组件内部 name 即标签名，避免手写字符串对不上
    [field.name]: field,
    [fieldGroup.name]: fieldGroup
  },
  data() {
    return {
      account: '',
      password: '',
      visiblePass: false, // 密码是否明文
      isLogining: false,  // 按钮 loading
      agree: false,       // F-08：是否已阅读并同意用户协议与隐私政策
      userInfo: {}
    };
  },

  methods: {
    clearText() {
      this.account = '';
    },

    // 预留的校验钩子（当前为空实现），loginSubmit 里调用，后续加规则不用改调用点
    validate() {

    },

    // 真正发登录请求：成功写 token → 跳「我的」页；失败弹后端 errmsg
    login() {
      let loginData = this.getLoginData();
      authLoginByAccount(loginData).then(res => {
        this.userInfo = res.data.data.userInfo;
        // 关键一步：token 落到 localStorage. Authorization
        // —— 之后所有请求（含智能导购的 SSE）都从这里取凭证
        setLocalStorage({
          Authorization: res.data.data.token,
          avatar: this.userInfo.avatarUrl,
          nickName: this.userInfo.nickName
        });

        this.routerRedirect();
      }).catch(error => {
        // 业务错误（response.data 有 errno/errmsg）由拦截器 reject 回来；
        // 传输层错误（超时/断网/CORS）没有 data，兜底给通用文案，避免 TypeError 把提示吞掉
        showFailToast(error?.data?.errmsg || error?.response?.data?.errmsg || '登录失败，请稍后重试');
      });
    },

    // 点击入口：置 loading → 校验 → 调 login()
    // 注意 login() 内部是 promise，不会阻塞，所以 isLogining 会在同步流程结束后立刻复位
    loginSubmit() {
      // F-08：未同意协议不允许登录
      if (!this.agree) {
        showFailToast('请先阅读并同意《用户协议》和《隐私政策》');
        return;
      }
      this.isLogining = true;
      try {
        this.validate();
        this.login();
        this.isLogining = false;
      } catch (err) {
        console.log(err.message);
        this.isLogining = false;
      }
    },

    // 登录成功后：优先回到「被拦下来的原页面」，没有合法目标才回「我的」
    // redirect 由两处写入：
    //   1) router 守卫 —— to.fullPath（含 query 与动态参数，如 /items/detail/3）；
    //   2) utils/request.js 的 501 分支 —— 当前 hash 路径。
    // 只接受以 / 开头的站内路径：'#/login?redirect=https%3A%2F%2Fevil.com' 这类开放重定向必须挡掉。
    routerRedirect() {
      const raw = this.$route.query.redirect;
      const target =
        typeof raw === 'string' &&
        raw.startsWith('/') &&
        !raw.startsWith('//') &&        // 协议相对地址 //evil.com
        !raw.startsWith('/login')       // 回到登录页本身没有意义
          ? raw
          : '/user/';
      this.$router.replace(target).catch(() => {
        // 目标路由不存在 / 导航被中止时的兜底，避免用户卡在登录页
        window.location = '#/user/';
      });
    },

    // 组装请求体：字段名取决于账号类型（mobile / email / username 三选一）
    getLoginData() {
      const password = this.password;
      const account = this.getUserType(this.account);
      return {
        [account]: this.account,
        password: password
      };
    },

    // 账号类型判定：手机号正则 > 邮箱正则 > 用户名兜底
    getUserType(account) {
      const accountType = mobileReg.test(account)
        ? 'mobile'
        : emailReg.test(account)
        ? 'email'
        : 'username';
      return accountType;
    }
  }
};
</script>


<style lang="scss" scoped>
/* 页面容器：整屏背景 + design tokens 间距（--space-* 来自全局 scss） */
.login {
  position: relative;
  min-height: 100vh;
  background: var(--bg);
  padding: var(--space-8) var(--space-4) var(--space-6);
}

/* 品牌头：64px 渐变色块做 logo，名字与 slogan 依次排布 */
.brand_header {
  text-align: center;
  padding: var(--space-6) 0 var(--space-8);
  .brand_mark {
    width: 64px;
    height: 64px;
    margin: 0 auto; /* 块级元素水平居中 */
    border-radius: 18px;
    background: linear-gradient(135deg, var(--brand), var(--brand-deep));
    color: #fff;
    font-size: 34px;
    font-weight: 700;
    line-height: 64px; /* 与高度相等，实现单字垂直居中 */
    box-shadow: var(--shadow-2);
  }
  .brand_name {
    padding-top: var(--space-3);
    font-size: 22px;
    font-weight: 700;
    color: var(--text-1);
    letter-spacing: .5px;
  }
  .brand_slogan {
    padding-top: var(--space-1);
    font-size: 13px;
    color: var(--text-3);
  }
}

/* 表单卡片：白底 + 圆角 + 一级投影，是全站「卡片」的统一样式 */
.login_card {
  background: var(--card);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-1);
  padding: var(--space-6) var(--space-4);
}

/* F-08：协议同意行 */
.agree_row {
  display: flex;
  align-items: center;
  padding: 0 0 var(--space-3);
  font-size: 12px;
  color: var(--text-3);
  .agree_text {
    margin-left: 6px;
    line-height: 1.6;
  }
  a {
    color: var(--brand);
  }
}

/* 注册/忘记密码链接行：两端对齐 */
.link_row {
  padding: var(--space-3) 0 var(--space-4);
  a {
    font-size: 13px;
    color: var(--text-3);
  }
}

.login_footer {
  padding-top: var(--space-8);
  color: var(--text-3);
}
</style>
