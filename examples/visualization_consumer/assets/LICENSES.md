# Third-party assets

| File | Upstream | Version | License | Source URL | SHA-256 |
| --- | --- | --- | --- | --- | --- |
| `activity.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/activity.svg` | `2893f68eaee95972b13f47aef66a1c4ae93478fefc244c1fc1b5f64ed6095879` |
| `circle-check.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/circle-check.svg` | `16c9752f6c1bae21e8498e3358048aeabeb04755fa498625e76ce71ed9068799` |
| `circle-x.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/circle-x.svg` | `8f3d6705c5ade23ce55e9a2d62b221180038186bd887f97b80548f4c060b2255` |
| `clock.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/clock.svg` | `f1585445205a031f3e804899f4d9edd669d6610ea8b8cc61f818e4bab29b5994` |
| `database.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/database.svg` | `d83b662a3d943ef271713d722ddc739109b3aa1ec59e43eb642876b1c7978fd1` |
| `file-text.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/file-text.svg` | `9e14213cef9c6e4584dd054ef844254deed2f9c731cff3fc4df8f6b456ac3968` |
| `layers.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/layers.svg` | `c32b521c88129fb623156dcae50535389f85a0d9b88e07ed7251fc60cfd18ff1` |
| `pico.min.css` | Pico CSS | 2.0.6 | MIT | `https://cdn.jsdelivr.net/npm/@picocss/pico@2.0.6/css/pico.min.css` | `dd5fd5591afd81ee21dcc117ad85c014dc3f1f19dc2d7b7d101ea0acc29274c2` |
| `play.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/play.svg` | `ca8e5f148969332620ad9f9a99d3874114ceba0071ede488c1b8d7b60406657f` |
| `shield-check.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/shield-check.svg` | `23a85dd3e7e91c668026074674e513514110e716f7fec6be805120beda8a878d` |
| `triangle-alert.svg` | Lucide | 0.462.0 | ISC | `https://cdn.jsdelivr.net/npm/lucide-static@0.462.0/icons/triangle-alert.svg` | `dd080659e52159bb94479797dd032287f7a6b748cb62cd12ccf55f1588314df7` |

`icons.svg` 是上述 Lucide SVG 的逐一转录，同样适用 ISC；`theme.css` 为本项目自有代码，适用仓库 MIT 许可。

这些文件已本地化，页面运行时不访问网络。

## Project-owned files

| File | Owner | License | SHA-256 |
| --- | --- | --- | --- |
| icons.svg | this repository | MIT (repo licence) | 32fad6e50e1c036b7af4d35fe6c40d6b57fdd7995700a3f6affa3dbe80c03ab7 |
| theme.css | this repository | MIT (repo licence) | 443affb73c594ffe34f6ef0c319cf2dda6fd4dde2f8c1015d35cbd7048f1f9f2 |

These two digests are pinned so that an accidental edit to either file becomes visible; any intentional change must update the matching SHA-256 in this file. The pin covers the **exact bytes**, so `.gitattributes` declares `examples/visualization_consumer/assets/** -text`: without it, a Windows checkout with `core.autocrlf=true` rewrites the line endings and the pin stops matching on that machine only.
