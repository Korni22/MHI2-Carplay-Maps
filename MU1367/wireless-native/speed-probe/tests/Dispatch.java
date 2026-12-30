/* SPDX-License-Identifier: GPL-3.0-or-later. Host only. */
import java.lang.reflect.*;
import java.util.*;
import de.esolutions.fw.dsi.base.AbstractDispatcher;
import de.esolutions.fw.dsi.carvehiclestates.DSICarVehicleStatesDispatcher;
import org.dsi.ifc.base.DSIListener;
import org.dsi.ifc.carvehiclestates.*;
import org.dsi.ifc.global.CarBCSpeed;

/** Prints what the listeners of the dispatcher on the class path get; run with the factory class and with the patched one. */
public final class Dispatch {
    static DSICarVehicleStatesListener listener(String name, boolean fail) {
        return (DSICarVehicleStatesListener) Proxy.newProxyInstance(Dispatch.class.getClassLoader(), new Class<?>[] {DSICarVehicleStatesListener.class}, (o, m, x) -> {
            if (m.getName().equals("hashCode")) return name.hashCode();
            if (m.getName().equals("equals")) return o == x[0];
            if (m.getName().equals("toString")) return name;
            Object v = x[0] instanceof DynamicVehicleInfoHighFrequent ? ((DynamicVehicleInfoHighFrequent) x[0]).vehicleSpeed.speedValue : x[0];
            System.out.println(name + " " + m.getName() + " " + v + " " + x[1]);
            if (fail) throw new IllegalStateException("listener");
            return null;
        });
    }
    public static void main(String[] a) throws Exception {
        DSICarVehicleStatesDispatcher d = new DSICarVehicleStatesDispatcher(4);
        DynamicVehicleInfoHighFrequent p = new DynamicVehicleInfoHighFrequent(); p.vehicleSpeed = new CarBCSpeed(1, 33f, 0); p.realVehicleSpeed = new CarBCSpeed(1, 31.5f, 0);
        d.updateDynamicVehicleInfoHighFrequent(p, 1);
        d.addNotificationListener(14, listener("confirmed", false));
        d.addNotificationListener(4, listener("other", false));
        d.addUnconfirmedNotificationListener(14, listener("new", false));
        for (int valid : new int[] {1, 129, 1, 2, 130}) { System.out.println("call " + valid); d.updateDynamicVehicleInfoHighFrequent(p, valid); }
        d.updateDynamicVehicleInfoHighFrequent(p, 0);
        d.updateVINData("vin", 1); d.updateDrvSchoolSystem(true, 1);
        for (Method m : AbstractDispatcher.class.getMethods()) if (m.getName().equals("hasNotificationListeners")) System.out.println("has " + m.invoke(d, 14));
        String log = System.getProperty("probe");
        if (log != null) {
            Class<?> c = Class.forName("com.cpmap.rgi.SpeedProbe"); Field f = c.getDeclaredField("seq"); f.setAccessible(true);
            Field b = c.getDeclaredField("filling"); b.setAccessible(true); Object fill = b.get(null); Field num = fill.getClass().getDeclaredField("num"); num.setAccessible(true);
            int[] n = (int[]) num.get(fill); System.err.println("probe seq=" + f.get(null) + " valid=" + n[1] + "," + n[8 * 2 + 1] + " instance=" + n[2]);
        }
    }
}
