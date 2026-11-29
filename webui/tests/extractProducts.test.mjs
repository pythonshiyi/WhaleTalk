// 产物路径提取回归：此前硬编码「上限 4」，导致活动栏「本会话产物」最多只显示 4 个，
// 且逐条消息各调一次时同样被截断；扩展名列表也偏窄。本测试锁定：不限条数 + 扩展名补全 + 去重 + 误报防护。
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import extractProducts, { extractTurnArtifacts } from "../src/extractProducts.js";

const P = (s) => `D:\\work\\out\\${s}`;

describe("extractProducts 产物提取", () => {
  it("单条消息可提取 4 个以上产物（不再截断）", () => {
    const text = Array.from({ length: 8 }, (_, i) => `已生成 ${P("f" + i + ".png")}`).join("\n");
    assert.equal(extractProducts(text).length, 8);
  });

  it("扩展名补全：html/md/pdf/svg/css/js/mp4", () => {
    const names = ["a.html", "b.md", "c.pdf", "d.svg", "e.css", "f.js", "g.mp4"];
    const text = names.map((n) => P(n)).join(" ");
    assert.equal(extractProducts(text).length, names.length);
  });

  it("去重", () => {
    const text = `${P("a.png")} 又 ${P("a.png")}`;
    assert.equal(extractProducts(text).length, 1);
  });

  it("非 Windows 盘符路径不误报", () => {
    assert.deepEqual(extractProducts("see ./a.png and http://x/a.png please"), []);
  });

  it("limit 参数生效（默认不限，可显式截断）", () => {
    const text = Array.from({ length: 5 }, (_, i) => P("f" + i + ".txt")).join("\n");
    assert.equal(extractProducts(text).length, 5);
    assert.equal(extractProducts(text, 2).length, 2);
  });

  it("行尾标点会被清理", () => {
    const r = extractProducts(`见 ${P("a.pdf")}。`);
    assert.equal(r[0], P("a.pdf"));
  });
});

describe("extractTurnArtifacts 回合产物（补回非代码格式）", () => {
  it("run_python 脚本里写出的图片/文档路径能被提取（result 里没有路径）", () => {
    const tools = [{
      tool: "run_python",
      result: "执行成功",
      args: { code: `from docx import Document\nsave("${P("报告.docx")}")\nimg="${P("封面.png")}"` },
    }];
    const arts = extractTurnArtifacts(tools, "已生成", 12);
    assert.ok(arts.includes(P("报告.docx")), "docx 应被提取");
    assert.ok(arts.includes(P("封面.png")), "png 应被提取");
  });

  it("视频/音频产物（args.output）能被提取", () => {
    const tools = [
      { tool: "media_ffmpeg", result: "完成", args: { output: P("成片.mp4") } },
      { tool: "tts_save", result: "完成", args: { out: P("配音.mp3") } },
    ];
    const arts = extractTurnArtifacts(tools, "", 12);
    assert.ok(arts.includes(P("成片.mp4")));
    assert.ok(arts.includes(P("配音.mp3")));
  });

  it("只读工具的输入路径不误当产物", () => {
    const tools = [
      { tool: "read_file", result: "内容", args: { path: P("用户原始资料.docx") } },
      { tool: "write_file", result: `已写入 ${P("最终.py")}`, args: { path: P("最终.py") } },
    ];
    const arts = extractTurnArtifacts(tools, "", 12);
    assert.ok(!arts.includes(P("用户原始资料.docx")), "read_file 输入不应被当产物");
    assert.ok(arts.includes(P("最终.py")));
  });

  it("正文里的产物路径仍能提取", () => {
    const arts = extractTurnArtifacts([], `产物在 ${P("结果.pdf")}`, 12);
    assert.ok(arts.includes(P("结果.pdf")));
  });
});
