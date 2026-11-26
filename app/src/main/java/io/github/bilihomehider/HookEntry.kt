/* SPDX-License-Identifier: GPL-3.0-only
 * Derived from HackwoodL/io.github.bilihomehider.
 */
package io.github.bilihomehider

import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import de.robv.android.xposed.IXposedHookLoadPackage
import de.robv.android.xposed.XC_MethodHook
import de.robv.android.xposed.XposedBridge
import de.robv.android.xposed.XposedHelpers
import de.robv.android.xposed.callbacks.XC_LoadPackage
import java.lang.ref.WeakReference
import java.lang.reflect.Method
import java.util.IdentityHashMap
import java.util.WeakHashMap

/** 嵌入宿主后固定开启，只隐藏已适配首页后代中的 RecyclerView。 */
class HookEntry : IXposedHookLoadPackage {
    private val observers = WeakHashMap<View, WeakReference<FeedObserver>>()

    override fun handleLoadPackage(lpparam: XC_LoadPackage.LoadPackageParam) {
        if (!HomeScope.isTargetPackage(lpparam.packageName)) return
        isolateCallback("install") { installFragmentHooks(lpparam.classLoader) }
    }

    private fun installFragmentHooks(classLoader: ClassLoader) {
        val fragmentClass = XposedHelpers.findClassIfExists(Config.FRAGMENT_CLASS, classLoader)
        val recyclerClass = XposedHelpers.findClassIfExists(Config.RECYCLERVIEW_CLASS, classLoader)
        val managerClass = XposedHelpers.findClassIfExists(Config.FRAGMENT_MANAGER_CLASS, classLoader)
        val findFragment = managerClass?.let {
            XposedHelpers.findMethodExactIfExists(it, "findFragment", View::class.java)
        }
        if (fragmentClass == null || recyclerClass == null || findFragment == null) {
            XLog.errorOnce(
                "missing-classes",
                "未适配：Fragment=${fragmentClass != null}, RecyclerView=${recyclerClass != null}, findFragment=${findFragment != null}",
            )
            return
        }

        var hookCount = 0
        for (method in Config.FRAGMENT_LIFECYCLE_METHODS) {
            hookCount += XposedBridge.hookAllMethods(fragmentClass, method, object : XC_MethodHook() {
                override fun afterHookedMethod(param: MethodHookParam) {
                    isolateCallback("fragment") {
                        onFragmentLifecycle(param.thisObject, recyclerClass, findFragment)
                    }
                }
            }).size
        }
        if (hookCount == 0) {
            XLog.errorOnce("no-hooks", "未适配：没有可用的 Fragment 生命周期方法")
        } else {
            XLog.info("首页屏蔽已加载，生命周期 hook 数量=$hookCount")
        }
    }

    private fun onFragmentLifecycle(fragment: Any, recyclerClass: Class<*>, findFragment: Method) {
        val fragmentName = fragment.javaClass.name
        if (!HomeScope.shouldHide(fragmentName, ancestorClassNames(fragment))) return
        val root = XposedHelpers.callMethod(fragment, "getView") as? View ?: return
        val observer = observers[root]?.get() ?: FeedObserver(
            root, recyclerClass, findFragment, fragmentName,
        ).also {
            observers[root] = WeakReference(it)
            root.addOnAttachStateChangeListener(it)
        }
        observer.refresh()
    }

    /** 根视图持有此监听器；模块注册表和监听器都不强持有根视图。 */
    private class FeedObserver(
        root: View,
        private val recyclerClass: Class<*>,
        private val findFragment: Method,
        private val fragmentName: String,
    ) : View.OnAttachStateChangeListener, ViewTreeObserver.OnGlobalLayoutListener {
        private val rootRef = WeakReference(root)
        private var treeObserverRef: WeakReference<ViewTreeObserver>? = null
        private var scanQueued = false
        private var reportedHidden = false
        private val scan = Runnable {
            scanQueued = false
            isolateCallback("view") {
                rootRef.get()?.takeIf { it.isAttachedToWindow }?.let(::hideFeeds)
            }
        }

        fun refresh() {
            val root = rootRef.get() ?: return
            if (!root.isAttachedToWindow) return
            val treeObserver = root.viewTreeObserver
            if (treeObserverRef?.get() !== treeObserver) {
                removeLayoutListener()
                treeObserver.addOnGlobalLayoutListener(this)
                treeObserverRef = WeakReference(treeObserver)
            }
            hideFeeds(root)
        }

        override fun onViewAttachedToWindow(view: View) {
            isolateCallback("view") { refresh() }
        }

        override fun onViewDetachedFromWindow(view: View) {
            isolateCallback("view") {
                view.removeCallbacks(scan)
                scanQueued = false
                removeLayoutListener()
            }
        }

        override fun onGlobalLayout() {
            isolateCallback("view") {
                val root = rootRef.get() ?: return@isolateCallback
                if (!root.isAttachedToWindow || scanQueued) return@isolateCallback
                scanQueued = true
                if (!root.post(scan)) scanQueued = false
            }
        }

        private fun removeLayoutListener() {
            treeObserverRef?.get()?.takeIf { it.isAlive }?.removeOnGlobalLayoutListener(this)
            treeObserverRef = null
        }

        private fun hideFeeds(root: View) {
            val hidden = hideRecyclers(root, 0, IdentityHashMap())
            if (hidden > 0 && !reportedHidden) {
                reportedHidden = true
                XLog.info("首页列表已隐藏：fragment=$fragmentName, count=$hidden")
            }
        }

        private fun hideRecyclers(view: View, depth: Int, scopeByOwner: MutableMap<Any, Boolean>): Int {
            if (depth > Config.MAX_TREE_DEPTH) return 0
            if (recyclerClass.isInstance(view)) {
                // 外层首页视图也可能包含搜索或详情 Fragment，按列表的实际归属判定。
                val owner = findFragment.invoke(null, view) ?: return 0
                val shouldHide = scopeByOwner.getOrPut(owner) {
                    HomeScope.shouldHide(owner.javaClass.name, ancestorClassNames(owner))
                }
                if (!shouldHide || view.visibility == View.GONE) return 0
                view.visibility = View.GONE
                return 1
            }
            var hidden = 0
            if (view is ViewGroup) {
                for (index in 0 until view.childCount) {
                    hidden += hideRecyclers(view.getChildAt(index), depth + 1, scopeByOwner)
                }
            }
            return hidden
        }
    }
}

private fun ancestorClassNames(fragment: Any): List<String> {
    val names = ArrayList<String>()
    var parent = XposedHelpers.callMethod(fragment, "getParentFragment")
    while (parent != null && names.size < Config.MAX_ANCESTOR_DEPTH) {
        names.add(parent.javaClass.name)
        parent = XposedHelpers.callMethod(parent, "getParentFragment")
    }
    return names
}

/** 宿主回调中的适配错误不向宿主传播，也不伪装成成功。 */
private inline fun isolateCallback(phase: String, action: () -> Unit) {
    try {
        action()
    } catch (error: Throwable) {
        XLog.errorOnce(phase, "首页屏蔽失败：$phase", error)
    }
}
