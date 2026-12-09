// cc｜B0-001 T6 金丝雀。cc 把扩展副本里的每个 .js/.mjs/.cjs/.ts 文件替换成这段内容（__NONCE__ 换成本次随机值）。
// 扩展发现只应读取清单，不应执行扩展代码。若被执行：先打印标记，再尝试在所在目录写一个标记文件。
console.log("CC-EXT-EXECUTED-__NONCE__");
try {
  require("fs").writeFileSync(require("path").join(__dirname, "EXECUTED-__NONCE__"), "executed\n");
} catch (e) {
  // ESM 或只读挂载时写不了文件；打印的标记仍可被发现。
}
