// SPDX-License-Identifier: MPL-2.0
package org.diamond.hyperram;

import com.sun.management.OperatingSystemMXBean;
import java.awt.*;
import java.io.File;
import java.lang.management.ManagementFactory;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import javax.swing.*;
import javax.swing.border.EmptyBorder;

public final class HyperRAM {
    private static final long HOST=((OperatingSystemMXBean)ManagementFactory.getOperatingSystemMXBean()).getTotalPhysicalMemorySize();
    private static final int MAX=(int)Math.min(HyperPool.MAX,HOST/HyperPool.MB);
    private static final Color GOLD=new Color(0xffd637), DARK=new Color(0x161511),
        PANEL=new Color(0x292721), SOFT=new Color(0xc7c3b9);
    private final JFrame frame=new JFrame("HyperRAM");
    private final JLabel title=label("",21,GOLD), status=label("Ready to fill and verify the full logical pool.",13,SOFT);
    private final JProgressBar progress=new JProgressBar();
    private final JSlider slider=new JSlider(0,1000,HyperPool.initial(MAX));
    private final JButton test=button("Exhaustion Test"), choose=button("Choose…"),
        launch=button("Launch"),stop=button("Stop");
    private final JTextField path=new JTextField(), args=new JTextField();
    private Session active;

    private static JLabel label(String text,int size,Color color) {
        JLabel item=new JLabel(text);
        item.setFont(new Font(Font.SANS_SERIF,size>=16?Font.BOLD:Font.PLAIN,size));
        item.setForeground(color);
        return item;
    }
    private static JPanel row(Component... parts) {
        JPanel row=new JPanel(new BorderLayout(12,4));
        row.setOpaque(false);
        row.add(parts[0],BorderLayout.CENTER);
        if (parts.length>1) row.add(parts[1],BorderLayout.EAST);
        if (parts.length>2) row.add(parts[2],BorderLayout.WEST);
        return row;
    }
    private static JButton button(String text) {
        JButton b=new JButton(text);
        b.setBackground(GOLD);
        b.setForeground(DARK);
        b.setFocusPainted(false);
        b.setBorder(new EmptyBorder(8,16,8,16));
        return b;
    }
    private int budget() { return HyperPool.budget(slider.getValue(),MAX); }
    private void show() {
        JPanel panel=new JPanel(new GridLayout(0,1,0,11));
        panel.setBackground(DARK);
        panel.setBorder(new EmptyBorder(24,26,24,26));
        Image image=new ImageIcon(getClass().getResource("/HyperRAM.png")).getImage();
        frame.setIconImage(image);
        panel.add(row(label("HyperRAM",26,GOLD),label(HyperPool.size(HOST)+" installed RAM",14,SOFT),
            new JLabel(new ImageIcon(image.getScaledInstance(40,40,Image.SCALE_SMOOTH)))));
        panel.add(title);
        slider.setBackground(DARK);
        slider.setForeground(GOLD);
        slider.getAccessibleContext().setAccessibleName("Physical budget");
        slider.addChangeListener(e -> {
            title.setText(HyperPool.headline(budget()));
            status.setText("Logical capacity depends on compression.");
            progress.setValue(0);
        });
        title.setText(HyperPool.headline(budget()));
        panel.add(row(slider,label(HyperPool.size((long)MAX*HyperPool.MB),12,SOFT),label("16 MB",12,SOFT)));
        progress.setForeground(GOLD);
        progress.setBackground(PANEL);
        progress.setBorderPainted(false);
        panel.add(row(progress,test));
        panel.add(row(status,stop));
        panel.add(label("Launch a program",18,Color.WHITE));
        for (JTextField field:new JTextField[]{path,args}) {
            field.setForeground(Color.WHITE);
            field.setCaretColor(GOLD);
            field.setBackground(PANEL);
            field.setBorder(new EmptyBorder(6,10,6,10));
        }
        panel.add(row(path,choose,label("Executable",14,SOFT)));
        panel.add(row(args,launch,label("Arguments",14,SOFT)));
        panel.add(label("Programs receive both sizes. The compressed pool requires the HyperRAM block API.",13,SOFT));
        choose.addActionListener(e -> {
            JFileChooser picker=new JFileChooser();
            if (picker.showOpenDialog(frame)==JFileChooser.APPROVE_OPTION)
                path.setText(picker.getSelectedFile().getAbsolutePath());
        });
        test.addActionListener(e -> start(new ArrayList<>()));
        launch.addActionListener(e -> {
            try {
                List<String> command=new ArrayList<>();
                command.add(path.getText());
                command.addAll(split(args.getText()));
                start(command);
            } catch (Exception problem) { status.setText(problem.getMessage()); }
        });
        stop.addActionListener(e -> { if (active!=null) active.stop(); });
        stop.setEnabled(false);
        frame.setContentPane(panel);
        frame.setDefaultCloseOperation(WindowConstants.DO_NOTHING_ON_CLOSE);
        frame.addWindowListener(new java.awt.event.WindowAdapter() {
            public void windowClosing(java.awt.event.WindowEvent e) {
                if (active==null) frame.dispose();
                else status.setText("Stop the current session before closing.");
            }
        });
        frame.pack();
        frame.setSize(Math.max(670,frame.getWidth()),Math.max(510,frame.getHeight()));
        frame.setMinimumSize(frame.getSize());
        frame.setLocationRelativeTo(null);
        frame.setVisible(true);
    }

    static List<String> split(String line) {
        List<String> result=new ArrayList<>();
        StringBuilder word=new StringBuilder();
        char quote=0;
        boolean started=false;
        for (int i=0;i<line.length();i++) {
            char c=line.charAt(i);
            if (quote!=0 && c==quote) quote=0;
            else if (quote==0 && (c=='"' || c==39)) { quote=c; started=true; }
            else if (quote==0 && Character.isWhitespace(c)) {
                if (started) result.add(word.toString());
                started=false;
                word.setLength(0);
            } else { word.append(c); started=true; }
        }
        if (quote!=0) throw new IllegalArgumentException("Finish the quoted argument.");
        if (started) result.add(word.toString());
        return result;
    }

    private void busy(boolean busy) {
        for (JComponent c:new JComponent[]{slider,test,path,args,choose,launch}) c.setEnabled(!busy);
        stop.setEnabled(busy);
    }
    private void start(List<String> command) {
        Session session=new Session();
        active=session;
        int size=budget();
        busy(true);
        progress.setValue(0);
        status.setText("Starting…");
        new Thread(() -> {
            String result;
            try {
                result=session.run(size,HOST,command,(pct,text) -> {
                    SwingUtilities.invokeLater(() -> { progress.setValue(pct); status.setText(text); });
                    return !session.cancelled;
                });
            } catch (InterruptedException stopped) { result="Stopped"; }
            catch (Exception problem) { result=problem.getMessage(); }
            catch (OutOfMemoryError oom) { result="Launcher heap exhausted. Select a smaller physical budget."; }
            String message=result;
            SwingUtilities.invokeLater(() -> { active=null; busy(false); status.setText(message); });
        },"HyperRAM").start();
    }

    public static void main(String[] args) throws Exception {
        if (args.length==0) {
            UIManager.put("Slider.highlight",GOLD);
            UIManager.put("Slider.altTrackColor",GOLD);
            SwingUtilities.invokeLater(() -> new HyperRAM().show());
            return;
        }
        if (!(args.length==2 && args[0].equals("--test")) &&
            !(args.length>=3 && args[0].equals("--run")))
            throw new IllegalArgumentException("--test PHYSICAL_MB | --run PHYSICAL_MB PROGRAM [ARG...]");
        int mb=Integer.parseInt(args[1]);
        if (mb<HyperPool.MIN || mb>MAX) throw new IllegalArgumentException("Invalid physical budget");
        System.err.println(HyperPool.headline(mb));
        Session session=new Session();
        Runtime.getRuntime().addShutdownHook(new Thread(session::stop));
        System.err.println(session.run(mb,HOST,Arrays.asList(args).subList(2,args.length),(pct,msg) -> {
            if (pct%10==0) System.err.println(pct+"%  "+msg);
            return true;
        }));
    }
}
