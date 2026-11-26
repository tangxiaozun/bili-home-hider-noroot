/* SPDX-License-Identifier: GPL-3.0-only
 * Derived from HackwoodL/io.github.bilihomehider.
 */
package io.github.bilihomehider

/** 首页识别只使用已适配的宿主类名，不读取用户数据。 */
internal object Config {
    const val TARGET_PACKAGE = "tv.danmaku.bili"
    const val LOG_TAG = "BiliHomeHider"
    const val FRAGMENT_CLASS = "androidx.fragment.app.Fragment"
    const val FRAGMENT_MANAGER_CLASS = "androidx.fragment.app.FragmentManager"
    const val RECYCLERVIEW_CLASS = "androidx.recyclerview.widget.RecyclerView"
    const val HOME_CONTAINER_CLASS = "tv.danmaku.bili.ui.main2.HomeFragmentV2"
    const val MAX_ANCESTOR_DEPTH = 20
    const val MAX_TREE_DEPTH = 40

    val PROTECTED_FRAGMENT_KEYWORDS = listOf(
        "search", "dynamic", "history", "favorite", "space", "reply", "detail",
    )
    val FRAGMENT_LIFECYCLE_METHODS = listOf("onResume", "onViewCreated")
}
