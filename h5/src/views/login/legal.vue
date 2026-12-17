<!--
  legal.vue —— 用户协议 / 隐私政策（内测演示版）

  路由放在 /login 下（/login/agreement、/login/privacy），
  这样全局路由守卫的白名单（isAuthPath）天然放行，未登录用户也能阅读。
  正式对外运营前，请由业务/法务按实际收集的信息与处理方式补全并替换本页文案。
-->
<template>
  <div class="legal">
    <div class="legal_card">
      <template v-if="kind === 'privacy'">
        <h2>LeoMall 隐私政策（内测版）</h2>
        <p class="updated">更新日期：2026-12-17</p>
        <p>LeoMall 当前处于<strong>内测演示阶段，不提供真实收款</strong>。我们仅处理为完成内测所必需的信息，本政策说明我们收集哪些信息、为何收集以及你享有的权利。</p>
        <h3>一、我们收集的信息</h3>
        <ul>
          <li>账号信息：手机号/用户名、昵称、头像（用于登录与展示）。</li>
          <li>订单与收货信息：收货人、手机号、收货地址（用于演示下单流程）。</li>
          <li>使用信息：登录日志、浏览与搜索记录、智能导购会话内容（用于改进商品推荐与排查问题）。</li>
        </ul>
        <h3>二、信息的使用</h3>
        <ul>
          <li>提供账号登录、商品浏览、购物车、演示订单与售后功能。</li>
          <li>提供智能导购问答与推荐，仅在功能必需范围内处理会话内容。</li>
          <li>保障系统安全（如验证码、登录锁定、接口限流）。</li>
        </ul>
        <h3>三、存储与保护</h3>
        <p>数据存储于内测部署的服务器与数据库中；我们采取访问控制、密码加密存储、传输与最小权限等措施降低泄露风险。内测期数据可能被清理，请不要填写真实的敏感信息。</p>
        <h3>四、你的权利</h3>
        <p>你可以通过「我的 → 意见反馈」联系运营方，申请查询、更正或删除账号及个人信息。</p>
        <h3>五、联系我们</h3>
        <p>如对本政策有疑问，请通过「我的 → 意见反馈」联系我们。</p>
      </template>

      <template v-else>
        <h2>LeoMall 用户协议（内测版）</h2>
        <p class="updated">更新日期：2026-12-17</p>
        <p>欢迎参与 LeoMall 内测。请在使用前仔细阅读本协议；继续使用即表示你同意本协议。</p>
        <h3>一、内测说明</h3>
        <ul>
          <li>本系统为<strong>内测演示环境</strong>，所有商品、价格、库存、订单均为演示数据。</li>
          <li>系统当前<strong>不提供真实支付与收款</strong>：下单后显示“已支付”仅为演示流程，不会产生任何真实扣款，也不构成真实买卖合同。</li>
          <li>内测期间功能可能随时调整、暂停或清理数据，不承诺服务连续性。</li>
        </ul>
        <h3>二、账号与使用规范</h3>
        <ul>
          <li>请勿将账号用于任何违法用途，请勿攻击、探测或干扰系统正常运行。</li>
          <li>请勿填写真实银行卡、身份证件号等敏感信息；推荐使用测试数据参与内测。</li>
        </ul>
        <h3>三、内容与知识产权</h3>
        <p>站内文字、图片与界面设计用于内测演示，未经授权不得复制、传播或用于商业用途。</p>
        <h3>四、协议变更与联系</h3>
        <p>我们可能随内测进展更新本协议；如有疑问，请通过「我的 → 意见反馈」联系我们。</p>
      </template>

      <div class="legal_note">内测演示环境 · 不提供真实交易与收款</div>
      <van-button round block plain type="danger" @click="$router.back()">返回</van-button>
    </div>
  </div>
</template>

<script>
export default {
  name: 'legal-page',
  props: {
    kind: {
      type: String,
      default: 'agreement'
    }
  }
};
</script>

<style lang="scss" scoped>
.legal {
  min-height: 100vh;
  background: var(--bg);
  padding: var(--space-4);
  box-sizing: border-box;
}
.legal_card {
  background: var(--card);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-1);
  padding: var(--space-5) var(--space-4);
  color: var(--text-1);
  font-size: 14px;
  line-height: 1.8;
  h2 {
    margin: 0 0 var(--space-2);
    font-size: 18px;
    font-weight: 700;
  }
  h3 {
    margin: var(--space-4) 0 var(--space-1);
    font-size: 15px;
  }
  p { margin: 0 0 var(--space-2); }
  ul { margin: 0 0 var(--space-2); padding-left: 18px; }
  .updated { color: var(--text-3); font-size: 12px; }
}
.legal_note {
  margin: var(--space-4) 0;
  text-align: center;
  color: var(--text-3);
  font-size: 12px;
}
</style>