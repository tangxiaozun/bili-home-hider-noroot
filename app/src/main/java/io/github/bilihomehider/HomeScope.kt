/* SPDX-License-Identifier: GPL-3.0-only
 * Derived from HackwoodL/io.github.bilihomehider.
 */
package io.github.bilihomehider

/** 只有首页容器的后代可被处理；受保护页面及其后代始终排除。 */
internal object HomeScope {
    fun isTargetPackage(packageName: String): Boolean = packageName == Config.TARGET_PACKAGE

    fun shouldHide(fragmentClassName: String, ancestorClassNames: List<String>): Boolean {
        if (isProtected(fragmentClassName) || ancestorClassNames.any(::isProtected)) return false
        return Config.HOME_CONTAINER_CLASS in ancestorClassNames
    }

    private fun isProtected(className: String): Boolean =
        Config.PROTECTED_FRAGMENT_KEYWORDS.any { className.contains(it, ignoreCase = true) }
}
