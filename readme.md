# 交易盈亏比计算与记录 (PWA + Firebase)

## 部署到 GitHub Pages
1. 将压缩包内所有文件（`index.html`、`manifest.json`、`sw.js`、`firebase-config.js`、`icon-192.svg`、`icon-512.svg`）上传到你的 GitHub 仓库根目录。
2. 在仓库 Settings -> Pages 中开启 GitHub Pages，访问生成的 HTTPS 网址。
3. 在手机浏览器（iOS Safari 点「添加到主屏幕」，Android Chrome 点「安装应用」）即可作为独立仿生 App 使用。

## 接入 Firebase 云端同步
1. 在 Firebase Console 开启 **Authentication（Google 登录）** 与 **Cloud Firestore**。
2. 将你的 GitHub Pages 域名（如 `username.github.io`）添加到 Firebase Authentication -> Settings -> Authorized domains。
3. 把你的 `firebaseConfig` 填入 `firebase-config.js`（或直接在网页右上角「云端同步」弹窗中粘贴保存），登录后即可多端同步交易规则、本金、长期持仓白名单与历史数据。
