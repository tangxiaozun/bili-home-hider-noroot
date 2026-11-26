/* SPDX-License-Identifier: GPL-3.0-only */
package io.github.bilihomehider

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeScopeTest {
    private val home = "tv.danmaku.bili.ui.main2.HomeFragmentV2"
    private val feed = "com.bilibili.pegasus.IndexFragment"

    @Test
    fun onlyTheStandardBilibiliPackageIsEligible() {
        assertTrue(HomeScope.isTargetPackage("tv.danmaku.bili"))
        assertFalse(HomeScope.isTargetPackage("tv.danmaku.bilibilihd"))
        assertFalse(HomeScope.isTargetPackage("com.bilibili.app.in"))
        assertFalse(HomeScope.isTargetPackage("tv.danmaku.bili.other"))
    }

    @Test
    fun directAndNestedHomeDescendantsAreHidden() {
        assertTrue(HomeScope.shouldHide(feed, listOf(home)))
        assertTrue(HomeScope.shouldHide("com.bilibili.live.PageFragment", listOf("app.TabFragment", home)))
    }

    @Test
    fun theHomeContainerAndUnrelatedPegasusPagesAreNotHidden() {
        assertFalse(HomeScope.shouldHide(home, emptyList()))
        assertFalse(HomeScope.shouldHide(feed, emptyList()))
        assertFalse(HomeScope.shouldHide(feed, listOf("app.OtherFragment")))
        assertFalse(HomeScope.shouldHide(feed, listOf("app.HomeFragmentV2")))
    }

    @Test
    fun protectedPagesAreExcludedEvenUnderHome() {
        val protectedPages = listOf(
            "app.SearchFragment", "app.DynamicFragment", "app.VideoDetailFragment",
            "app.HistoryFragment", "app.FavoriteFragment", "app.SpaceFragment", "app.ReplyFragment",
        )
        for (page in protectedPages) {
            assertFalse(page, HomeScope.shouldHide(page, listOf(home)))
            assertFalse(page, HomeScope.shouldHide(feed, listOf(page, home)))
        }
    }

    @Test
    fun protectedMatchingIgnoresCase() {
        assertFalse(HomeScope.shouldHide("app.SEARCHFragment", listOf(home)))
    }
}
