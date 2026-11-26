/* SPDX-License-Identifier: GPL-3.0-only
 * Derived from HackwoodL/io.github.bilihomehider.
 */
package io.github.bilihomehider

import android.util.Log
import java.util.Collections

/** 仅向 logcat 写适配状态；同类失败在每个进程中只报告一次。 */
internal object XLog {
    private val reportedFailures = Collections.synchronizedSet(mutableSetOf<String>())

    fun info(message: String) {
        Log.i(Config.LOG_TAG, message)
    }

    fun errorOnce(key: String, message: String, error: Throwable? = null) {
        if (reportedFailures.add(key)) Log.e(Config.LOG_TAG, message, error)
    }
}
