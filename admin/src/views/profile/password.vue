<template>
  <div class="app-container">
    <!-- P0-3：初始密码登录后强制到本页，这里给出明确原因，避免被误认为页面卡死 -->
    <el-alert
      v-if="mustChangePassword"
      type="warning"
      :closable="false"
      show-icon
      :title="$t('profile_password.tip')"
      style="max-width: 600px; margin: 0 0 16px 50px;"
    />
    <el-form ref="dataForm" :rules="rules" :model="dataForm" status-icon label-position="left" label-width="100px" style="width: 400px; margin-left:50px;">
      <el-form-item :label="$t('profile_password.form.old_password')" prop="oldPassword">
        <el-input v-model="dataForm.oldPassword" type="password"/>
      </el-form-item>
      <el-form-item :label="$t('profile_password.form.new_password')" prop="newPassword">
        <el-input v-model="dataForm.newPassword" type="password" autocomplete="off"/>
      </el-form-item>
      <el-form-item :label="$t('profile_password.form.new_password_2')" prop="newPassword2">
        <el-input v-model="dataForm.newPassword2" type="password" autocomplete="off"/>
      </el-form-item>
    </el-form>
    <div style="margin-left:100px;">
      <el-button @click="cancel">{{ $t('app.button.cancel') }}</el-button>
      <el-button type="primary" @click="change">{{ $t('app.button.confirm') }}</el-button>
    </div>
  </div>
</template>

<script>
import { changePassword } from '@/api/profile'
import { checkNewPassword } from '@/utils/password-policy'

export default {
  name: 'ChangePassword',
  computed: {
    mustChangePassword() {
      return this.$store.getters.mustChangePassword
    }
  },
  data() {
    var validatePass = (rule, value, callback) => {
      // 空值交给 required 规则（checkNewPassword 对空值返回 ''），避免两条规则给出互相矛盾的文案
      const msg = checkNewPassword(value)
      if (msg) {
        callback(new Error(msg))
      } else {
        callback()
      }
    }
    var validatePass2 = (rule, value, callback) => {
      if (value === '') {
        callback(new Error('请再次输入密码'))
      } else if (value !== this.dataForm.newPassword) {
        callback(new Error('两次输入密码不一致!'))
      } else {
        callback()
      }
    }
    return {
      dataForm: {
        oldPassword: '',
        newPassword: '',
        newPassword2: ''
      },
      rules: {
        oldPassword: [
          { required: true, message: '旧密码不能为空', trigger: 'blur' }
        ],
        newPassword: [
          { required: true, message: '新密码不能为空', trigger: 'blur' },
          { validator: validatePass, trigger: 'blur' }
        ],
        newPassword2: [
          { required: true, message: '确认密码不能为空', trigger: 'blur' },
          { validator: validatePass2, trigger: 'blur' }
        ]
      }
    }
  },
  methods: {
    cancel() {
      this.dataForm = {
        oldPassword: '',
        newPassword: '',
        newPassword2: ''
      }
      this.$nextTick(() => {
        this.$refs['dataForm'].clearValidate()
      })
    },
    change() {
      this.$refs['dataForm'].validate((valid) => {
        if (!valid) {
          return
        }
        changePassword(this.dataForm).then(response => {
          // P0-3：改密成功 → 解除强制跳转标记，并回到首页，避免停在改密页被误认为"没生效"
          this.$store.commit('SET_MUST_CHANGE_PASSWORD', false)
          this.$notify.success({
            title: '成功',
            message: '修改密码成功'
          })
          this.$router.replace('/')
        }).catch(response => {
          this.$notify.error({
            title: '失败',
            message: (response && response.data && response.data.errmsg) || '修改密码失败'
          })
        })
      })
    }
  }
}
</script>
