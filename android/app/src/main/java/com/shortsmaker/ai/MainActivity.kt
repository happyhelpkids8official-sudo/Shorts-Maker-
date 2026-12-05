package com.shortsmaker.ai

import android.content.ContentValues
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

private val Night = Color(0xFF10101C)
private val Panel = Color(0xFF1B1B2B)
private val Purple = Color(0xFF9B72FF)
private val Blue = Color(0xFF4F8CFF)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { ShortsMakerScreen() }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ShortsMakerScreen() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var selected by remember { mutableStateOf<Uri?>(null) }
    var filename by remember { mutableStateOf("") }
    var length by remember { mutableIntStateOf(30) }
    var language by remember { mutableStateOf("Auto-detect") }
    var resolution by remember { mutableIntStateOf(720) }
    var jobId by remember { mutableStateOf<String?>(null) }
    var status by remember { mutableStateOf("Select a video you own or are authorized to use.") }
    var jobState by remember { mutableStateOf("") }
    var serverProgress by remember { mutableFloatStateOf(0f) }
    var uploadProgress by remember { mutableFloatStateOf(0f) }
    var clips by remember { mutableStateOf<List<JSONObject>>(emptyList()) }
    var busy by remember { mutableStateOf(false) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            selected = uri
            filename = context.contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                val column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (cursor.moveToFirst() && column >= 0) cursor.getString(column) else "Selected video"
            } ?: "Selected video"
            status = "Ready to upload: $filename"
            clips = emptyList()
        }
    }

    MaterialTheme(colorScheme = darkColorScheme(primary = Purple, background = Night, surface = Panel)) {
        Scaffold(containerColor = Night) { padding ->
            LazyColumn(Modifier.fillMaxSize().padding(padding).padding(horizontal = 20.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp), contentPadding = PaddingValues(vertical = 24.dp)) {
                item {
                    Text("SHORTS MAKER AI", color = Color.White, style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Black)
                    Text("Turn your video into vertical clips", color = Color.LightGray)
                }
                item {
                    Card(colors = CardDefaults.cardColors(containerColor = Panel), shape = RoundedCornerShape(24.dp)) {
                        Column(Modifier.fillMaxWidth().padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                            Text("Create your Shorts", color = Color.White, style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold)
                            Text("Upload a creator-owned video. The backend analyzes the complete video, transcribes speech, ranks moments, and renders captioned vertical MP4s.", color = Color.LightGray)
                            Button(onClick = { picker.launch(arrayOf("video/*")) }, enabled = !busy,
                                modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) {
                                Text(if (filename.isBlank()) "Choose video" else "Change video")
                            }
                            if (filename.isNotBlank()) Text(filename, color = Color(0xFFB7A1FF))
                            Text("Clip duration", color = Color.White, fontWeight = FontWeight.SemiBold)
                            Row(horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                                listOf(15, 30, 45, 60, 90).forEach { seconds ->
                                    FilterChip(selected = length == seconds, onClick = { length = seconds },
                                        label = { Text("${seconds}s") }, enabled = !busy)
                                }
                            }
                            ChoiceRow("Language", language, listOf("Auto-detect", "English", "Hindi", "Nepali"), !busy) { language = it }
                            ChoiceRow("Export", "${resolution}p", listOf("720p", "1080p"), !busy) { resolution = it.removeSuffix("p").toInt() }
                            Button(onClick = {
                                val uri = selected ?: return@Button
                                busy = true
                                jobState = "uploading"
                                clips = emptyList()
                                scope.launch {
                                    try {
                                        val created = kotlinx.coroutines.withContext(Dispatchers.IO) {
                                            upload(uri, length, language, resolution) { sent, total ->
                                                scope.launch(Dispatchers.Main) { uploadProgress = if (total > 0) sent.toFloat() / total else 0f }
                                            }
                                        }
                                        jobId = created.getString("id")
                                        status = "Upload complete. Job ${jobId?.take(8)} is queued."
                                        jobState = "queued"
                                        while (true) {
                                            delay(2000)
                                            val snapshot = kotlinx.coroutines.withContext(Dispatchers.IO) { getJob(jobId!!) }
                                            jobState = snapshot.optString("status")
                                            serverProgress = snapshot.optDouble("progress", 0.0).toFloat() / 100f
                                            status = snapshot.optString("message", jobState)
                                            clips = snapshot.optJSONArray("clips")?.let { array ->
                                                (0 until array.length()).map { array.getJSONObject(it) }
                                            } ?: emptyList()
                                            if (jobState == "completed" || jobState == "failed" || jobState == "cancelled") {
                                                if (jobState == "failed") status = snapshot.optString("error", "Processing failed")
                                                break
                                            }
                                        }
                                    } catch (e: Exception) {
                                        jobState = "failed"
                                        status = e.message ?: "Request failed. Check your backend URL and connection."
                                    } finally { busy = false }
                                }
                            }, enabled = selected != null && !busy, modifier = Modifier.fillMaxWidth().height(54.dp),
                                shape = RoundedCornerShape(18.dp), colors = ButtonDefaults.buttonColors(containerColor = Purple)) {
                                Text(if (busy) "PROCESSING…" else "ONE-CLICK AUTO CLIP", fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
                if (busy && jobState == "uploading") item {
                    ProgressPanel("Uploading video", uploadProgress, "Upload bytes sent")
                }
                if (jobId != null && jobState != "uploading") item {
                    ProgressPanel("${jobState.replaceFirstChar { it.uppercase() }}", serverProgress, status)
                }
                if (status.isNotBlank()) item { Text(status, color = Color.LightGray) }
                if (clips.isNotEmpty()) item {
                    Text("Generated clips (${clips.size})", color = Color.White, style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.Bold)
                }
                items(clips) { clip ->
                    Card(colors = CardDefaults.cardColors(containerColor = Panel), shape = RoundedCornerShape(16.dp)) {
                        Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween) {
                            Column(Modifier.weight(1f)) {
                                Text("Vertical Short", color = Color.White, fontWeight = FontWeight.Bold)
                                Text("${clip.optDouble("start").toInt()}s – ${clip.optDouble("end").toInt()}s", color = Color.LightGray)
                            }
                            Button(onClick = {
                                val currentJob = jobId ?: return@Button
                                scope.launch {
                                    try {
                                        val path = clip.getString("download_path")
                                        val name = kotlinx.coroutines.withContext(Dispatchers.IO) { download(currentJob, path) }
                                        status = "Saved $name to Downloads/ShortsMaker"
                                    } catch (e: Exception) { status = "Download failed: ${e.message}" }
                                }
                            }) { Text("Save MP4") }
                        }
                    }
                }
                item {
                    Text("Only upload media you have permission to process. No platform-protected downloads are supported.",
                        color = Color.Gray, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun ChoiceRow(title: String, selected: String, options: List<String>, enabled: Boolean, onSelect: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(title, color = Color.White, fontWeight = FontWeight.SemiBold)
        Row(horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            options.forEach { option ->
                FilterChip(selected == option, onClick = { onSelect(option) }, label = { Text(option) }, enabled = enabled)
            }
        }
    }
}

@Composable
private fun ProgressPanel(title: String, progress: Float, detail: String) {
    Card(colors = CardDefaults.cardColors(containerColor = Panel), shape = RoundedCornerShape(16.dp)) {
        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, color = Color.White, fontWeight = FontWeight.Bold)
            LinearProgressIndicator(progress = { progress.coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth())
            Text(detail, color = Color.LightGray)
        }
    }
}

private fun auth(connection: HttpURLConnection) {
    connection.setRequestProperty("Accept", "application/json")
    if (BuildConfig.API_TOKEN.isNotBlank()) connection.setRequestProperty("Authorization", "Bearer ${BuildConfig.API_TOKEN}")
}

private fun upload(uri: Uri, duration: Int, language: String, resolution: Int,
                   onProgress: (Long, Long) -> Unit): JSONObject {
    val context = appContext ?: throw IllegalStateException("Application context unavailable")
    val resolver = context.contentResolver
    val total = resolver.openFileDescriptor(uri, "r")?.use { it.statSize } ?: -1L
    val boundary = "----ShortsMaker${UUID.randomUUID()}"
    val url = URL("${BuildConfig.API_BASE_URL}/jobs")
    val connection = (url.openConnection() as HttpURLConnection).apply {
        requestMethod = "POST"; doOutput = true; connectTimeout = 30_000; readTimeout = 60_000
        setChunkedStreamingMode(64 * 1024); setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary"); auth(this)
    }
    BufferedOutputStream(connection.outputStream).use { out ->
        fun field(name: String, value: String) {
            out.write("--$boundary\r\nContent-Disposition: form-data; name=\"$name\"\r\n\r\n$value\r\n".toByteArray())
        }
        field("clip_duration", duration.toString()); field("language", language); field("resolution", resolution.toString())
        out.write("--$boundary\r\nContent-Disposition: form-data; name=\"video\"; filename=\"video.mp4\"\r\nContent-Type: application/octet-stream\r\n\r\n".toByteArray())
        resolver.openInputStream(uri)?.use { input ->
            val buffer = ByteArray(64 * 1024); var sent = 0L
            while (true) {
                val count = input.read(buffer); if (count < 0) break
                out.write(buffer, 0, count); sent += count; onProgress(sent, total)
            }
        } ?: throw IllegalStateException("Cannot read selected video")
        out.write("\r\n--$boundary--\r\n".toByteArray())
    }
    val code = connection.responseCode
    val body = (if (code in 200..299) connection.inputStream else connection.errorStream)
        ?.bufferedReader()?.use { it.readText() } ?: ""
    connection.disconnect()
    if (code !in 200..299) throw IllegalStateException("Upload failed ($code): $body")
    return JSONObject(body)
}

private fun getJob(id: String): JSONObject {
    val connection = (URL("${BuildConfig.API_BASE_URL}/jobs/$id").openConnection() as HttpURLConnection).apply {
        connectTimeout = 15_000; readTimeout = 20_000; auth(this)
    }
    val code = connection.responseCode
    val body = (if (code in 200..299) connection.inputStream else connection.errorStream).bufferedReader().use { it.readText() }
    connection.disconnect()
    if (code !in 200..299) throw IllegalStateException("Status request failed ($code): $body")
    return JSONObject(body)
}

private fun download(jobId: String, path: String): String {
    val connection = (URL(BuildConfig.API_BASE_URL + path).openConnection() as HttpURLConnection).apply {
        connectTimeout = 30_000; readTimeout = 120_000; auth(this)
    }
    if (connection.responseCode !in 200..299) throw IllegalStateException("Server returned ${connection.responseCode}")
    val resolver = appContext!!.contentResolver
    val name = "short-${UUID.randomUUID().toString().take(8)}.mp4"
    val values = ContentValues().apply {
        put(MediaStore.MediaColumns.DISPLAY_NAME, name)
        put(MediaStore.MediaColumns.MIME_TYPE, "video/mp4")
        if (Build.VERSION.SDK_INT >= 29) put(MediaStore.MediaColumns.RELATIVE_PATH, "${Environment.DIRECTORY_MOVIES}/ShortsMaker")
    }
    val collection = if (Build.VERSION.SDK_INT >= 29) MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                     else MediaStore.Video.Media.EXTERNAL_CONTENT_URI
    val destination = resolver.insert(collection, values) ?: throw IllegalStateException("Could not create Downloads media entry")
    try {
        connection.inputStream.use { input -> resolver.openOutputStream(destination)?.use { output -> input.copyTo(output) } }
    } catch (e: Exception) { resolver.delete(destination, null, null); throw e }
    finally { connection.disconnect() }
    return name
}

private var appContext: android.content.Context? = null
