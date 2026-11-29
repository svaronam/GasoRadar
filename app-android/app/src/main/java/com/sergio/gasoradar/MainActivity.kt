package com.sergio.gasoradar

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.View
import android.webkit.JavascriptInterface
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.FrameLayout
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout

/**
 * GasoRadar: abre el panel que sirve la Raspberry (por defecto http://homelab2:8807, por Tailscale).
 * Si no hay conexión enseña una pantalla propia para reintentar o cambiar la dirección.
 * Los enlaces de «Cómo llegar» se abren en Google Maps.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private lateinit var swipe: SwipeRefreshLayout
    private val prefs by lazy { getSharedPreferences("gasoradar", Context.MODE_PRIVATE) }
    private var servidor: String
        get() = prefs.getString("servidor", DEFECTO) ?: DEFECTO
        set(v) = prefs.edit().putString("servidor", v).apply()

    @SuppressLint("SetJavaScriptEnabled", "JavascriptInterface")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        web = findViewById(R.id.web)
        swipe = findViewById(R.id.swipe)
        val raiz: View = findViewById(R.id.raiz)

        ViewCompat.setOnApplyWindowInsetsListener(raiz) { v, insets ->
            val b = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            insets
        }

        web.setBackgroundColor(0xFF0F1312.toInt())
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true  // la clave del panel y las preferencias se guardan aquí
        web.addJavascriptInterface(Puente(), "GasoNative")

        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val u = request?.url ?: return false
                if (u.scheme == "file" || mismoServidor(u)) return false
                // Google Maps y cualquier otro enlace externo, fuera de la app
                try { startActivity(Intent(Intent.ACTION_VIEW, u)) } catch (_: Exception) { }
                return true
            }

            override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                if (request?.isForMainFrame == true) sinConexion()
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                swipe.isRefreshing = false
            }
        }

        swipe.setColorSchemeColors(0xFFF5B544.toInt())
        swipe.setProgressBackgroundColorSchemeColor(0xFF1C2321.toInt())
        swipe.setOnChildScrollUpCallback { _, _ -> web.scrollY > 0 }
        swipe.setOnRefreshListener { cargar() }

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack() && web.url?.startsWith("file:") != true) web.goBack()
                else { isEnabled = false; onBackPressedDispatcher.onBackPressed(); isEnabled = true }
            }
        })

        cargar()
    }

    private fun mismoServidor(u: Uri): Boolean {
        val s = Uri.parse(servidor)
        return u.host == s.host && u.port == s.port
    }

    private fun cargar() {
        web.loadUrl(servidor.trimEnd('/') + "/")
    }

    private fun sinConexion() {
        swipe.isRefreshing = false
        web.loadUrl("file:///android_asset/sin_conexion.html")
    }

    /** Diálogo para cambiar la dirección del servidor (también desde el pie del panel). */
    private fun pedirServidor() {
        val campo = EditText(this).apply {
            setText(servidor)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setSelection(text.length)
        }
        val marco = FrameLayout(this).apply {
            val m = (20 * resources.displayMetrics.density).toInt()
            setPadding(m, m / 2, m, 0)
            addView(campo)
        }
        AlertDialog.Builder(this)
            .setTitle("Dirección de GasoRadar")
            .setMessage("La de la Raspberry donde está instalado, con el puerto.")
            .setView(marco)
            .setPositiveButton("Guardar") { _, _ ->
                var v = campo.text.toString().trim()
                if (v.isNotEmpty()) {
                    if (!v.startsWith("http")) v = "http://$v"
                    servidor = v.trimEnd('/')
                    cargar()
                }
            }
            .setNeutralButton("Por defecto") { _, _ -> servidor = DEFECTO; cargar() }
            .setNegativeButton("Cancelar", null)
            .show()
    }

    inner class Puente {
        @JavascriptInterface fun servidor(): String = servidor
        @JavascriptInterface fun reintentar() = runOnUiThread { cargar() }
        @JavascriptInterface fun cambiarServidor() = runOnUiThread { pedirServidor() }
    }

    companion object {
        const val DEFECTO = "http://homelab2:8807"
    }
}
