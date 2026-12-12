# 参与贡献

感谢你愿意改进 Zgent。这个仓库优先接受**可验证的小改动**：修一个明确的 bug、
补一条回归测试，比大而全的重构更容易合入。

## 开发环境

需要 Python 3.11+。

```bash
git clone https://github.com/jhaoz833/Zgent.git
cd Zgent
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS / Linux: source .venv/bin/activate
pip install -e ".[test]"         # 跑测试
pip install -e ".[test,build]"   # 还要打桌面版时
```

## 提交前自检

```bash
python -m pytest                 # 全量测试必须通过
python -m compileall -q zgent tests
```

改了桌面打包、自动更新或前端资源时，再跑一次：

```bash
python build_windows.py --clean
```

它会打包并跑一遍接口自检；自检失败就不该发版。

## 代码约定

- 运行时依赖尽量少，新增依赖要在 PR 里说明原因；
- `zgent/web/` 下的前端资源不引入构建工具链，保持能被浏览器直接加载；
- 新功能带测试，修 bug 先写能复现的测试；
- 用户可见文案用中文，代码风格跟随所在文件的既有写法；
- 不要提交 `.keys/`、`.env`、`*.pem` 或任何真实 API key；更新签名私钥只存在
  发布环境的 secrets 里。

## 提交与 PR

- 提交信息使用 `feat:` / `fix:` / `docs:` / `test:` / `ci:` / `release:` 前缀；
- 一个 PR 只做一件事，说明「为什么」而不只是「改了什么」；
- 改动用户可见行为时，同步更新 `CHANGELOG.md` 的未发布段落——发布流水线会把
  该版本段落直接作为 Release Notes；
- 涉及认证、更新签名、文件写入边界的改动，请在 PR 里写清威胁模型和验证方式。

## 发布

发布流程见 [RELEASING.md](RELEASING.md)。维护者打 `v*` 标签后，GitHub Actions
会自动打包、签名更新清单并发布。
