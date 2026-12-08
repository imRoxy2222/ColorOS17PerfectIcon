// WebUI 用：输出「包名<TAB>应用名」，供适配状态列表显示应用名。
// 运行时由 webui.sh 调用：
//   CLASSPATH=<模块目录>/labels.dex app_process /system/bin --nice-name=labeldump LabelDump
//
// 修改后重新生成 dex（需要 Android SDK build-tools 与 platform）：
//   javac --release 11 -cp $ANDROID_HOME/platforms/android-36/android.jar -d classes LabelDump.java
//   d8 --min-api 21 --output out classes/LabelDump.class
//   cp out/classes.dex ../../labels.dex
//
// 不用 ActivityThread.systemMain()（在 Android 15 上会被系统杀掉），
// 改为反射 AppGlobals.getPackageManager() + 每个 APK 的 Resources 解析 labelRes。
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.ResolveInfo;
import android.content.res.AssetManager;
import android.content.res.Configuration;
import android.content.res.Resources;
import android.util.DisplayMetrics;

import java.lang.reflect.Method;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

public class LabelDump {
  public static void main(String[] args) throws Exception {
    Class<?> ag = Class.forName("android.app.AppGlobals");
    Object ipm = ag.getMethod("getPackageManager").invoke(null);
    Method queryIntentActivities = ipm.getClass().getMethod(
        "queryIntentActivities", Intent.class, String.class, long.class, int.class);
    Method getApplicationInfo = ipm.getClass().getMethod(
        "getApplicationInfo", String.class, long.class, int.class);

    Intent intent = new Intent(Intent.ACTION_MAIN);
    intent.addCategory(Intent.CATEGORY_LAUNCHER);
    Object slice = queryIntentActivities.invoke(ipm, intent, null, 0L, 0);
    List<?> items = (List<?>) slice.getClass().getMethod("getList").invoke(slice);

    Set<String> pkgs = new LinkedHashSet<>();
    for (Object o : items) {
      pkgs.add(((ResolveInfo) o).activityInfo.packageName);
    }

    DisplayMetrics metrics = Resources.getSystem().getDisplayMetrics();
    Configuration config = Resources.getSystem().getConfiguration();
    Method addAssetPath = AssetManager.class.getMethod("addAssetPath", String.class);
    java.lang.reflect.Constructor<Resources> resCtor = Resources.class.getConstructor(
        AssetManager.class, DisplayMetrics.class, Configuration.class);

    for (String pkg : pkgs) {
      String label = pkg;
      try {
        ApplicationInfo ai = (ApplicationInfo) getApplicationInfo.invoke(ipm, pkg, 0L, 0);
        CharSequence cs = ai.nonLocalizedLabel;
        if ((cs == null || cs.length() == 0) && ai.labelRes != 0) {
          AssetManager am = AssetManager.class.getDeclaredConstructor().newInstance();
          if (((Integer) addAssetPath.invoke(am, ai.sourceDir)) != 0) {
            Resources res = resCtor.newInstance(am, metrics, new Configuration(config));
            cs = res.getText(ai.labelRes);
          }
        }
        if (cs != null && cs.length() > 0) label = cs.toString();
      } catch (Throwable ignored) {
      }
      System.out.println(pkg + "\t" + label);
    }
  }
}
