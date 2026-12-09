package com.bionz.a7m3loader

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.security.MessageDigest
import java.util.concurrent.Executors

/**
 * Drives the v4 USB-to-RAM launch on the phone, handling the two things the host
 * runner does not have to: Android USB permission, and the 054C:0C02 -> 054C:0336
 * re-enumeration (which the OS surfaces as a brand new device needing a second
 * permission grant). Everything that blocks on USB runs on a single worker
 * thread; UI callbacks are posted to the main thread.
 *
 * Phases mirror execute_ram_launch: detect -> (entry auth to leave Mass Storage)
 * -> wait for the service device -> (second permission) -> stage MLV2.TAR to RAM
 * -> receipt -> teardown.
 */
class RamLoadController(context: Context, private val listener: Listener) {

    enum class Phase { IDLE, NEED_CAMERA, ENTRY_RUNNING, WAIT_SERVICE, SERVICE_READY, STAGING, DONE, ERROR }

    interface Listener {
        fun onState(phase: Phase, message: String)
        fun onLog(line: String)
        fun onProgress(done: Int, total: Int)
        fun onReceipt(text: String)
        /** Show the "Continue" button (true) when the service device is authorized and ready to stage. */
        fun onContinueAvailable(available: Boolean)
    }

    private val appContext = context.applicationContext
    private val manager = appContext.getSystemService(Context.USB_SERVICE) as UsbManager
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()

    private var phase = Phase.IDLE
    private var pendingDevice: UsbDevice? = null
    private var pendingGrant: ((UsbDevice) -> Unit)? = null
    private var pollsLeft = 0
    private var receiverRegistered = false

    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            if (intent.action != ACTION_USB_PERMISSION) return
            val device = intent.usbDevice()
            val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
            val grant = pendingGrant
            if (!granted || device == null) {
                fail("USB permission denied. Press the button to ask again.")
                return
            }
            pendingGrant = null
            grant?.invoke(device)
        }
    }

    // ---- public API (wired to the single screen) --------------------------

    fun registerReceiver() {
        if (receiverRegistered) return
        val filter = IntentFilter(ACTION_USB_PERMISSION)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            appContext.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("UnspecifiedRegisterReceiverFlag")
            appContext.registerReceiver(receiver, filter)
        }
        receiverRegistered = true
    }

    fun unregister() {
        if (receiverRegistered) runCatching { appContext.unregisterReceiver(receiver) }
        receiverRegistered = false
        worker.shutdownNow()
    }

    /** Status line text for the current bus state, without changing phase. */
    fun describeBus(): String {
        val pids = sonyPids()
        return when {
            pids.isEmpty() -> "No Sony camera on USB."
            else -> "USB: " + pids.sorted().joinToString(", ") { "054C:%04X".format(it) }
        }
    }

    /** The main button: begin from the current bus state, or resume after reconnect. */
    fun startOrContinue() {
        when (phase) {
            Phase.SERVICE_READY -> pendingDevice?.let { startService(it) }
            Phase.STAGING, Phase.ENTRY_RUNNING -> {} // busy
            else -> begin()
        }
    }

    // ---- phases ------------------------------------------------------------

    private fun begin() {
        setPhase(Phase.NEED_CAMERA, "Looking for the camera on USB…")
        listener.onContinueAvailable(false)
        val devices = sonyDevices()
        val service = devices[SenserPids.SERVICE]
        val massStorage = devices[SenserPids.MASS_STORAGE]
        when {
            service != null -> {
                log("Service device already present (054C:0336).")
                requestPermission(service) { startService(it) }
            }
            massStorage != null -> requestPermission(massStorage) { runEntryAuth(it) }
            devices.containsKey(SenserPids.AUTO) ->
                fail("The camera is in USB Auto (054C:0C01). Set Setup › USB Connection › Mass Storage and reconnect.")
            devices.isEmpty() ->
                fail("Camera not found (054C:0C02). Set USB Connection to Mass Storage and plug in the cable.")
            else -> fail("PID Sony no soportado: " + devices.keys.sorted().joinToString { "054C:%04X".format(it) } + ".")
        }
    }

    private fun runEntryAuth(device: UsbDevice) {
        setPhase(Phase.ENTRY_RUNNING, "Authenticating in Mass Storage mode…")
        worker.execute {
            var pipe: AndroidSenserPipe? = null
            try {
                pipe = AndroidSenserPipe.open(manager, device)
                val auth = SenserAuth(pipe)
                auth.start()
                auth.authenticate()
                auth.stop()
                log("entry_auth_ok — camera will re-enumerate as service mode (054C:0336).")
                main.post { waitForService() }
            } catch (e: Exception) {
                mainFail("Entry authentication failed: ${e.message}")
            } finally {
                pipe?.close()
            }
        }
    }

    private fun waitForService() {
        setPhase(Phase.WAIT_SERVICE, "Waiting for service mode (054C:0336)… grant the USB permission if asked.")
        listener.onContinueAvailable(false)
        pollsLeft = 120 // ~60 s at 500 ms
        pollForService()
    }

    private fun pollForService() {
        val service = sonyDevices()[SenserPids.SERVICE]
        if (service != null) {
            log("Service device appeared (054C:0336).")
            requestPermission(service) {
                pendingDevice = it
                setPhase(Phase.SERVICE_READY, "Service mode authorized. Press Continue to send MLV2.TAR to RAM.")
                listener.onContinueAvailable(true)
            }
            return
        }
        if (--pollsLeft <= 0) {
            fail("The camera did not switch to service mode (054C:0336). Reconnect the cable and try again.")
            return
        }
        main.postDelayed({ pollForService() }, 500)
    }

    private fun startService(device: UsbDevice) {
        setPhase(Phase.STAGING, "Sending MLV2.TAR to the camera's RAM…")
        listener.onContinueAvailable(false)
        worker.execute {
            var pipe: AndroidSenserPipe? = null
            try {
                val libJit = readAsset("libJit.so", PIN_LIBJIT)
                val tar = readAsset("MLV2.TAR", PIN_MLV2)
                log("Bundle OK: libJit.so ${libJit.size} B, MLV2.TAR ${tar.size} B.")
                pipe = AndroidSenserPipe.open(manager, device)
                val auth = SenserAuth(pipe)
                auth.start()
                try {
                    auth.authenticate()
                    log("service_auth_ok")
                    val client = JiritsuClient(SenserDevice(pipe), JiritsuSession.WRITES, log = ::log)
                    val receipt = SenserRamLaunch.stageMlv2ToRam(
                        client, libJit, tar,
                        sleepMs = { ms -> try { Thread.sleep(ms) } catch (_: InterruptedException) {} },
                        onProgress = { done, total -> main.post { listener.onProgress(done, total) } },
                        event = ::log,
                    )
                    if (receipt != null) main.post { listener.onReceipt(receipt) }
                    main.post {
                        setPhase(Phase.DONE, "Done. Unplug USB and open MENU › tab 7 (Mods).")
                    }
                } finally {
                    runCatching { auth.stop() }.onSuccess { log("service_stop_ok") }
                }
            } catch (e: Exception) {
                mainFail("RAM upload failed: ${e.message}")
            } finally {
                pipe?.close()
            }
        }
    }

    // ---- helpers -----------------------------------------------------------

    private fun sonyDevices(): Map<Int, UsbDevice> =
        manager.deviceList.values.filter { it.vendorId == SenserPids.VID }.associateBy { it.productId }

    /** Sony PIDs currently on the bus (054C:xxxx). */
    fun sonyPids(): Set<Int> = sonyDevices().keys

    private fun requestPermission(device: UsbDevice, onGranted: (UsbDevice) -> Unit) {
        if (manager.hasPermission(device)) { onGranted(device); return }
        registerReceiver()
        pendingDevice = device
        pendingGrant = onGranted
        val intent = Intent(ACTION_USB_PERMISSION).setPackage(appContext.packageName)
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0
        manager.requestPermission(device, PendingIntent.getBroadcast(appContext, 0, intent, flags))
        log("Requesting USB permission for 054C:%04X...".format(device.productId))
    }

    private fun readAsset(name: String, pinnedSha256: String): ByteArray {
        val bytes = appContext.assets.open(name).use { it.readBytes() }
        val sha = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
        if (sha != pinnedSha256) {
            throw SenserTransportException("$name SHA-256 mismatch (asset is $sha, expected $pinnedSha256)")
        }
        return bytes
    }

    private fun setPhase(p: Phase, message: String) {
        phase = p
        listener.onState(p, message)
    }

    private fun log(line: String) = main.post { listener.onLog(line) }

    private fun fail(message: String) {
        setPhase(Phase.ERROR, message)
        listener.onContinueAvailable(false)
    }

    private fun mainFail(message: String) = main.post { fail(message) }

    companion object {
        const val ACTION_USB_PERMISSION = "com.bionz.a7m3loader.USB_PERMISSION"
        const val PIN_LIBJIT = "3bfc3b7e750051cd2c5f569b05134a994d72116fa4785b3df8add0148841976b"
        const val PIN_MLV2 = "f0a362c272763f7aa3dd941872c43c91e994642107a8e403dec9430412eeb2f9"
    }
}

internal fun Intent.usbDevice(): UsbDevice? =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
    } else {
        @Suppress("DEPRECATION")
        getParcelableExtra(UsbManager.EXTRA_DEVICE)
    }
