plugins {
    alias(libs.plugins.android)
    alias(libs.plugins.kotlin)
    alias(libs.plugins.compose)
    alias(libs.plugins.serialization)
}
android {
    namespace = "io.monori.app"
    compileSdk = 36
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    ndkVersion = "28.2.13676358"
    defaultConfig {
        applicationId = "io.monori.app"
        minSdk = 26
        ndk { abiFilters += listOf("arm64-v8a", "x86_64") }
        targetSdk = 36
        versionCode = 2
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        versionName = "0.2"
        val callbackHost = providers.gradleProperty("monoriCallbackHost").orElse("monori.alchemmist.xyz").get()
        require(callbackHost.matches(Regex("[a-z0-9.-]+")))
        manifestPlaceholders["callbackHost"] = callbackHost
        buildConfigField("String", "CALLBACK_HOST", "\"$callbackHost\"")
    }
    buildFeatures { compose = true; buildConfig = true }
    buildTypes.named("release") {
        isMinifyEnabled = true
        proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "keep.pro")
    }
}
kotlin { jvmToolchain(17) }
abstract class BuildKernel : DefaultTask() {
    @get:OutputDirectory abstract val destination: DirectoryProperty
    @get:Inject abstract val runner: ExecOperations
    @get:Input abstract val ndk: Property<String>
    @TaskAction fun build() {
        runner.exec {
            commandLine("bash", "../native/build.sh", ndk.get(), destination.get().asFile)
        }
    }
}
androidComponents.onVariants { variant ->
    val task = tasks.register<BuildKernel>("kernel${variant.name.replaceFirstChar { it.uppercase() }}") {
        ndk.set(androidComponents.sdkComponents.sdkDirectory.map { "${it.asFile}/ndk/${android.ndkVersion}" })
        inputs.files(fileTree("../native") { exclude("target/**") }, fileTree("../../kernel"), "../../Cargo.toml")
    }
    variant.sources.jniLibs!!.addGeneratedSourceDirectory(task, BuildKernel::destination)
}
dependencies {
    implementation(platform(libs.bom))
    implementation(libs.material)
    implementation(libs.activity)
    implementation(libs.lifecycle)
    implementation(libs.viewmodel)
    implementation(libs.nav)
    implementation(libs.json)
    implementation(libs.http)
    testImplementation(libs.junit)
    testImplementation(libs.mock)
    androidTestImplementation(platform(libs.bom))
    androidTestImplementation(libs.runner)
    androidTestImplementation(libs.android.junit)
    androidTestImplementation(libs.compose.test)
}
