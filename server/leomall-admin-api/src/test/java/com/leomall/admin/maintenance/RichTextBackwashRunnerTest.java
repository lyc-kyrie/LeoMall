package com.leomall.admin.maintenance;

import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.Test;

/**
 * B4-2 回洗过滤单测：只对真正含危险特征的行落库，普通演示富文本（_src/style=""/video/controls=）不误报。
 */
public class RichTextBackwashRunnerTest {

    @Test
    public void detectsScriptAndEventHandlers() {
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<p>hi</p><script>alert(1)</script>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<img src=x onerror=alert(1)>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<a href=\"javascript:alert(1)\">x</a>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<iframe src=\"http://evil\"></iframe>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<svg onload=\"alert(1)\"></svg>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<p ONCLICK = \"x()\">y</p>"));
        Assertions.assertTrue(RichTextBackwashRunner.isDangerous("<a href=\"data:text/html;base64,xxx\">y</a>"));
    }

    @Test
    public void demoRichTextWithEditorAttrsAndVideoIsNotDangerous() {
        // litemall 演示数据真实形态：编辑器私有 _src、空 style、controls=、video/source 标签
        String demo = "<p><img src=\"http://yanxuan.nosdn.127.net/a.jpg\" _src=\"http://yanxuan.nosdn.127.net/a.jpg\" style=\"\"/></p>"
                + "<video class=\"video-js vjs-default-skin\" controls=\"\" preload=\"auto\" data-setup=\"{}\">"
                + "<source src=\"https://example.com/a.mp4\" type='video/mp4'></video>";
        Assertions.assertFalse(RichTextBackwashRunner.isDangerous(demo));
    }

    @Test
    public void plainAndEmptyAreNotDangerous() {
        Assertions.assertFalse(RichTextBackwashRunner.isDangerous(null));
        Assertions.assertFalse(RichTextBackwashRunner.isDangerous(""));
        Assertions.assertFalse(RichTextBackwashRunner.isDangerous("<p><strong>ok</strong></p>"));
        Assertions.assertFalse(RichTextBackwashRunner.isDangerous("<p>only = yes, online = yes, one=1</p>"));
    }
}