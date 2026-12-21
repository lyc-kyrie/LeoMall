#!/usr/bin/env python3
"""生成 JMeter 5.6.3 压测脚本（Java 17 兼容，轮询用 __groovy，不用 __javaScript）。
产出：s1-oversell.jmx / s2-limit.jmx / s3a-ratelimit-user.jmx / s3b-ratelimit-ip.jmx
运行：jmeter -n -t s1-oversell.jmx -l s1.jtl -Jsample_variables=username,errno,claimId,pollStatus
"""

TEMPLATE = '''<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2" properties="5.0" jmeter="5.6.3">
  <hashTree>
    <TestPlan guiclass="TestPlanGui" testclass="TestPlan" testname="{name}" enabled="true">
      <boolProp name="TestPlan.functional_mode">false</boolProp>
      <boolProp name="TestPlan.serialize_threadgroups">true</boolProp>
      <elementProp name="TestPlan.user_defined_variables" elementType="Arguments" guiclass="ArgumentsPanel" testclass="Arguments" testname="Variables" enabled="true">
        <collectionProp name="Arguments.arguments"/>
      </elementProp>
      <stringProp name="TestPlan.user_define_classpath"></stringProp>
    </TestPlan>
    <hashTree>
      <ThreadGroup guiclass="ThreadGroupGui" testclass="ThreadGroup" testname="{name}" enabled="true">
        <stringProp name="ThreadGroup.on_sample_error">continue</stringProp>
        <elementProp name="ThreadGroup.main_controller" elementType="LoopController" guiclass="LoopControlPanel" testclass="LoopController" testname="Loop" enabled="true">
          <boolProp name="LoopController.continue_forever">false</boolProp>
          <stringProp name="LoopController.loops">{loops}</stringProp>
        </elementProp>
        <stringProp name="ThreadGroup.num_threads">{threads}</stringProp>
        <stringProp name="ThreadGroup.ramp_time">{ramp}</stringProp>
        <boolProp name="ThreadGroup.scheduler">false</boolProp>
        <stringProp name="ThreadGroup.duration"></stringProp>
        <stringProp name="ThreadGroup.delay"></stringProp>
        <boolProp name="ThreadGroup.same_user_on_next_iteration">true</boolProp>
      </ThreadGroup>
      <hashTree>
        <CSVDataSet guiclass="TestBeanGUI" testclass="CSVDataSet" testname="users" enabled="true">
          <stringProp name="filename">{csv}</stringProp>
          <stringProp name="fileEncoding">UTF-8</stringProp>
          <stringProp name="variableNames">username,token,ip</stringProp>
          <boolProp name="ignoreFirstLine">true</boolProp>
          <stringProp name="delimiter">,</stringProp>
          <boolProp name="quotedData">false</boolProp>
          <boolProp name="recycle">{recycle}</boolProp>
          <boolProp name="stopThread">{stop_thread}</boolProp>
          <stringProp name="shareMode">shareMode.all</stringProp>
        </CSVDataSet>
        <hashTree/>
        <HeaderManager guiclass="HeaderPanel" testclass="HeaderManager" testname="headers" enabled="true">
          <collectionProp name="HeaderManager.headers">
            <elementProp name="" elementType="Header">
              <stringProp name="Header.name">X-Leomall-Token</stringProp>
              <stringProp name="Header.value">${{token}}</stringProp>
            </elementProp>
            <elementProp name="" elementType="Header">
              <!-- N5：后端改用 IpUtil 可信代理边界，直连压测(回环对端)经 X-Real-IP 注入模拟 IP；
                   X-Forwarded-For 不再被无条件信任 -->
              <stringProp name="Header.name">X-Real-IP</stringProp>
              <stringProp name="Header.value">${{ip}}</stringProp>
            </elementProp>
          </collectionProp>
        </HeaderManager>
        <hashTree/>
{timer}        <HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="claim-{coupon}" enabled="true">
          <elementProp name="HTTPsampler.Arguments" elementType="Arguments" guiclass="HTTPArgumentsPanel" testclass="Arguments" testname="args" enabled="true">
            <collectionProp name="Arguments.arguments"/>
          </elementProp>
          <stringProp name="HTTPSampler.domain">127.0.0.1</stringProp>
          <stringProp name="HTTPSampler.port">8081</stringProp>
          <stringProp name="HTTPSampler.protocol">http</stringProp>
          <stringProp name="HTTPSampler.path">/leomall/wx/seckill/claim/{coupon}</stringProp>
          <stringProp name="HTTPSampler.method">POST</stringProp>
          <boolProp name="HTTPSampler.follow_redirects">true</boolProp>
          <boolProp name="HTTPSampler.auto_redirects">false</boolProp>
          <boolProp name="HTTPSampler.use_keepalive">true</boolProp>
          <boolProp name="HTTPSampler.DO_MULTIPART_POST">false</boolProp>
          <stringProp name="HTTPSampler.connect_timeout">5000</stringProp>
          <stringProp name="HTTPSampler.response_timeout">30000</stringProp>
        </HTTPSamplerProxy>
        <hashTree>
          <JSONPostProcessor guiclass="JSONPostProcessorGui" testclass="JSONPostProcessor" testname="errno" enabled="true">
            <stringProp name="JSONPostProcessor.referenceNames">errno</stringProp>
            <stringProp name="JSONPostProcessor.jsonPathExprs">$.errno</stringProp>
            <stringProp name="JSONPostProcessor.match_numbers">1</stringProp>
            <stringProp name="JSONPostProcessor.defaultValues">NA</stringProp>
          </JSONPostProcessor>
          <hashTree/>
          <JSONPostProcessor guiclass="JSONPostProcessorGui" testclass="JSONPostProcessor" testname="claimId" enabled="true">
            <stringProp name="JSONPostProcessor.referenceNames">claimId</stringProp>
            <stringProp name="JSONPostProcessor.jsonPathExprs">$.data.claimId</stringProp>
            <stringProp name="JSONPostProcessor.match_numbers">1</stringProp>
            <stringProp name="JSONPostProcessor.defaultValues">NONE</stringProp>
          </JSONPostProcessor>
          <hashTree/>
        </hashTree>
{poll}      </hashTree>
    </hashTree>
  </hashTree>
</jmeterTestPlan>
'''

TIMER = '''        <ConstantTimer guiclass="ConstantTimerGui" testclass="ConstantTimer" testname="pace" enabled="true">
          <stringProp name="ConstantTimer.delay">{ms}</stringProp>
        </ConstantTimer>
        <hashTree/>
'''

POLL = '''        <WhileController guiclass="WhileControllerGui" testclass="WhileController" testname="poll-result" enabled="true">
          <stringProp name="WhileController.condition">${{__groovy(vars.get("claimId") != null &amp;&amp; vars.get("claimId") != "NONE" &amp;&amp; vars.get("pollStatus") != "SUCCESS" &amp;&amp; vars.get("pollStatus") != "FAILED" &amp;&amp; (vars.get("pollCount") == null ? 0 : Integer.parseInt(vars.get("pollCount"))) &lt; 15)}}</stringProp>
        </WhileController>
        <hashTree>
          <CounterConfig guiclass="CounterConfigGui" testclass="CounterConfig" testname="pollCount" enabled="true">
            <stringProp name="CounterConfig.start">1</stringProp>
            <stringProp name="CounterConfig.end">1000</stringProp>
            <stringProp name="CounterConfig.incr">1</stringProp>
            <stringProp name="CounterConfig.name">pollCount</stringProp>
            <stringProp name="CounterConfig.format"></stringProp>
            <boolProp name="CounterConfig.per_user">true</boolProp>
          </CounterConfig>
          <hashTree/>
          <ConstantTimer guiclass="ConstantTimerGui" testclass="ConstantTimer" testname="poll-interval" enabled="true">
            <stringProp name="ConstantTimer.delay">1000</stringProp>
          </ConstantTimer>
          <hashTree/>
          <HTTPSamplerProxy guiclass="HttpTestSampleGui" testclass="HTTPSamplerProxy" testname="poll-result" enabled="true">
            <elementProp name="HTTPsampler.Arguments" elementType="Arguments" guiclass="HTTPArgumentsPanel" testclass="Arguments" testname="args" enabled="true">
              <collectionProp name="Arguments.arguments"/>
            </elementProp>
            <stringProp name="HTTPSampler.domain">127.0.0.1</stringProp>
            <stringProp name="HTTPSampler.port">8081</stringProp>
            <stringProp name="HTTPSampler.protocol">http</stringProp>
            <stringProp name="HTTPSampler.path">/leomall/wx/seckill/result?claimId=${{claimId}}&amp;couponId={coupon}</stringProp>
            <stringProp name="HTTPSampler.method">GET</stringProp>
            <boolProp name="HTTPSampler.follow_redirects">true</boolProp>
            <boolProp name="HTTPSampler.auto_redirects">false</boolProp>
            <boolProp name="HTTPSampler.use_keepalive">true</boolProp>
            <boolProp name="HTTPSampler.DO_MULTIPART_POST">false</boolProp>
            <stringProp name="HTTPSampler.connect_timeout">5000</stringProp>
            <stringProp name="HTTPSampler.response_timeout">30000</stringProp>
          </HTTPSamplerProxy>
          <hashTree>
            <JSONPostProcessor guiclass="JSONPostProcessorGui" testclass="JSONPostProcessor" testname="pollStatus" enabled="true">
              <stringProp name="JSONPostProcessor.referenceNames">pollStatus</stringProp>
              <stringProp name="JSONPostProcessor.jsonPathExprs">$.data.status</stringProp>
              <stringProp name="JSONPostProcessor.match_numbers">1</stringProp>
              <stringProp name="JSONPostProcessor.defaultValues">PROCESSING</stringProp>
            </JSONPostProcessor>
            <hashTree/>
          </hashTree>
        </hashTree>
'''


def gen(fname, name, threads, ramp, loops, csv, coupon, timer_ms=0,
        poll=False, recycle='false', stop_thread='true'):
    xml = TEMPLATE.format(
        name=name, threads=threads, ramp=ramp, loops=loops, csv=csv,
        coupon=coupon, recycle=recycle, stop_thread=stop_thread,
        timer=TIMER.format(ms=timer_ms) if timer_ms else '',
        poll=POLL.format(coupon=coupon) if poll else '')
    with open(fname, 'w', encoding='utf-8') as f:
        f.write(xml)
    print('generated', fname)


if __name__ == '__main__':
    # S1 超卖：1000 用户各抢 1 次券901(库存100)，成功者轮询结果
    gen('s1-oversell.jmx', 'S1-oversell', 1000, 2, 1, 'tokens.csv', 901, poll=True)
    # S2 限领：20 用户各抢 6 次券902(限领2,库存500)，300ms 间隔避开用户限流
    gen('s2-limit.jmx', 'S2-limit', 20, 1, 6, 's2-users.csv', 902, timer_ms=300)
    # S3a 用户限流：同一用户 30 并发同 IP -> 预期约 5 过 25 个 429
    gen('s3a-ratelimit-user.jmx', 'S3a-ratelimit-user', 30, 0, 1,
        's3a-user.csv', 903, recycle='true', stop_thread='false')
    # S3b IP 限流：100 不同用户同 IP -> 预期约 50 过 50 个 429
    gen('s3b-ratelimit-ip.jmx', 'S3b-ratelimit-ip', 100, 0, 1, 's3b-users.csv', 903)