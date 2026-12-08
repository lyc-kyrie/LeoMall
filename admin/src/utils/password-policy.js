/**
 * 密码策略的唯一出口，与后端 AdminPasswordPolicy 保持口径一致。
 * 任何「写入密码」的表单校验都应该引用这里，不要各自写死长度和文案。
 *
 * 这里只做「前端本来就该知道」的部分：最小长度、空白字符。
 * 「不得等于初始口令」由服务端判定并回传 errmsg —— 前端不再持有初始口令字面量，
 * 否则默认口令会被打进生产 bundle，等于把门牌上的密码公开。
 */

/** 最小长度，对应 AdminPasswordPolicy.MIN_LENGTH */
export const PASSWORD_MIN_LENGTH = 6

/** 长度不足文案，对应 AdminPasswordPolicy.LENGTH_MESSAGE */
export const LENGTH_MESSAGE = '密码长度不能小于6位'

/** 全空白文案，对应 AdminPasswordPolicy.BLANK_MESSAGE */
export const BLANK_MESSAGE = '密码不能全为空格'

/**
 * 校验一个「新密码」是否满足策略。
 * 空值返回 ''：空值由表单的 required 规则负责，避免两条规则给出两套文案。
 * 登录页不要调用：长度是写入端约束，放登录页会把历史短口令账号永久挡在外面。
 *
 * @param {string} raw 明文密码
 * @returns {string} 空字符串表示通过，否则返回错误文案
 */
export function checkNewPassword(raw) {
  if (!raw) {
    return ''
  }
  if (raw.trim() === '') {
    return BLANK_MESSAGE
  }
  if (raw.length < PASSWORD_MIN_LENGTH) {
    return LENGTH_MESSAGE
  }
  return ''
}
