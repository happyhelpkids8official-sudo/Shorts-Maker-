package com.shortsmaker.ai

import android.app.Application

class ShortsMakerApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        appContext = applicationContext
    }
}
