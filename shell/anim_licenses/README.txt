内置动画用到的开源组件（第一次做动画时由软件从下面的地址下载，按软件随附的校验值核对后使用，不随安装包分发）

HyperFrames 0.10.46
  许可：Apache License 2.0，全文见本文件夹 HyperFrames-LICENSE.txt（Copyright 2026 HeyGen, Inc.）
  源码：https://github.com/heygen-com/hyperframes/tree/v0.10.46
  它依赖的 npm 包（puppeteer-core、esbuild 等）各自的许可见 软件文件夹「第三方许可.md」的「内置动画」一节，下载后的许可原文在各包自己的文件夹里。
  小薇没有改动 HyperFrames 的代码，只通过命令行调用它。

Sculta（sculta-3d 0.4.7，WASM 版）
  许可：GNU General Public License v3.0 or later，全文见本文件夹 Sculta-LICENSE-GPL-3.0.txt
  对应版本的源码：https://github.com/wrong-nebula/sculta/tree/v0.4.7
  npm 包：https://registry.npmmirror.com/sculta-3d/-/sculta-3d-0.4.7.tgz（与 https://registry.npmjs.org/ 上同名包逐字节一致）
  小薇没有改动 Sculta 的代码，只作为独立程序调用它。

Chrome for Testing 的 chrome-headless-shell 158.0.8127.107（只在电脑上没有 Edge 时才下载）
  许可：Chromium 的 BSD 式许可及其第三方组件许可，全文随下载的压缩包一起放在 LICENSE.headless_shell
  来源：https://googlechromelabs.github.io/chrome-for-testing/
